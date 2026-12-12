"""Telegram bot, Python 3.10+, no external dependencies. Run on your own host."""
import json, os, sqlite3, time, urllib.request, urllib.error, re
from pathlib import Path
import io, uuid
from updates import validate, parse_raw, compare, render, datekey, keys
P=Path(__file__).parent
TOKEN=os.environ['BOT_TOKEN']; ADMIN=os.environ.get('ADMIN_ID',''); BASE='https://api.telegram.org/bot'+TOKEN+'/'
DB=sqlite3.connect(P/'subscriptions.sqlite3'); DB.execute('CREATE TABLE IF NOT EXISTS subs(chat INTEGER PRIMARY KEY, query TEXT, last TEXT)'); DB.commit()
DB.execute("CREATE TABLE IF NOT EXISTS versions (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, payload TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP)")
DB.execute("CREATE TABLE IF NOT EXISTS state (k TEXT PRIMARY KEY, v TEXT)")
DB.commit()
def api(method, **params):
 req=urllib.request.Request(BASE+method,data=json.dumps(params).encode(),headers={'Content-Type':'application/json'})
 with urllib.request.urlopen(req,timeout=65) as r:return json.load(r)['result']
def send(chat,text):
 for chunk in split(text):api('sendMessage',chat_id=chat,text=chunk,disable_web_page_preview=True)
def split(text):
 chunk=''
 for line in text.splitlines():
  if len((chunk+line).encode('utf-16-le'))//2>3500:yield chunk;chunk=''
  chunk+=line+'\n'
 if chunk:yield chunk

def norm(s):return re.sub(r'\s+',' ',s.lower().replace('ё','е').replace('металлистов','металистов').replace('дмитрия ульянова','дм. ульянова')).strip()
def get(k):
 r=DB.execute('SELECT v FROM state WHERE k=?',(k,)).fetchone();return r[0] if r else None
def put(k,v):DB.execute('INSERT OR REPLACE INTO state VALUES (?,?)',(k,v));DB.commit()
def load():
 r=DB.execute('SELECT payload FROM versions WHERE id=?',(get('active'),)).fetchone()
 return json.loads(r[0]) if r else json.loads((P/'data.json').read_text())
def save_version(d):
 c=DB.execute('INSERT INTO versions(date,payload) VALUES (?,?)',(d['date'],json.dumps(d,ensure_ascii=False)));put('active',str(c.lastrowid));return c.lastrowid
if not get('active'):save_version(validate(load()))
def document(chat,name,content):
 boundary=uuid.uuid4().hex
 body=(f'--{boundary}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat}\r\n--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{name}"\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n').encode()+content.encode()+f'\r\n--{boundary}--\r\n'.encode()
 req=urllib.request.Request(BASE+'sendDocument',data=body,headers={'Content-Type':'multipart/form-data; boundary='+boundary})
 with urllib.request.urlopen(req,timeout=65) as r:json.load(r)
def read_document(doc):
 if doc.get('file_size',0)>2_000_000:raise ValueError('Файл больше 2 МБ')
 path=api('getFile',file_id=doc['file_id'])['file_path']
 with urllib.request.urlopen('https://api.telegram.org/file/bot'+TOKEN+'/'+path,timeout=30) as r:return r.read(2_000_001).decode('utf-8-sig')
def stage(chat,raw):
 try:
  d=validate(json.loads(raw)) if raw.lstrip().startswith('{') else parse_raw(raw)
  d.setdefault('source',raw)
  if datekey(d['date'])<datekey(load()['date']):raise ValueError('Дата старше активного графика. Для истории используйте архив.')
  report=compare(load(),d); key=uuid.uuid4().hex[:8];put('draft',json.dumps({'key':key,'data':d},ensure_ascii=False));
  document(chat,'comparison.txt',report);document(chat,'preview.txt',render(d));document(chat,'source.txt',d['source']);send(chat,f"Черновик {key}: {d['date']}, строк {len(d['rows'])}, предупреждений {len(d.get('warnings',[]))}. Сверьте preview.txt с исходником полностью. Если нашли ошибку — загрузите исправленный JSON или исходник заново. Для подтверждения /approve {key}. /cancel — отменить. Автоматического размещения в канале нет.")
 except Exception as e:send(chat,'Импорт отклонён: '+str(e)[:500])
def signature(d,q):
 parts=q.split('|');street=norm(parts[0]);area=norm(parts[1]) if len(parts)>1 else ''
 return sorted((norm(r['area']),norm(r['street']),r['houses'],d['schedule'][r['g']]) for r in d['rows'] if street in norm(r['street']) and (not area or area in norm(r['area'])))
def notify_changes(old,new):
 count=0;failed=0
 for c,q,last in DB.execute('SELECT chat,query,last FROM subs').fetchall():
  if signature(old,q)!=signature(new,q):
   try:send(c,'Изменение адресного графика:\n'+lookup(q));count+=1;time.sleep(.12)
   except Exception:failed+=1
  DB.execute('UPDATE subs SET last=? WHERE chat=?',(lookup(q),c));DB.commit()
 return count,failed

def lookup(query):
 data=load(); parts=query.split('|'); street=norm(parts[0]);area=norm(parts[1]) if len(parts)>1 else ''
 if len(street)<2:return 'Укажите название улицы (от двух букв).'
 rows=[r for r in data['rows'] if street in norm(r['street']) and (not area or area in norm(r['area']))]
 head='⚡ '+data['date']+'\n'+query+'\n'
 if not rows:return head+'Адрес не найден в списке. Это не означает, что отключений нет.'
 if len(rows)>30:return head+'Слишком много совпадений. Уточните запрос: улица | населённый пункт.'
 return head+'\n'+'\n\n'.join(f"{r['area']} • {r['street']}\nГруппа {r['g']}: {data['schedule'][r['g']]}\n{r['houses'] or 'Номера не указаны'}" for r in rows)+'\n\nСверьте номер дома, исключения и чётность. При нескольких группах или пересечении номеров уточните у поставщика.'
def handler(msg):
 chat=msg['chat']['id'];user=msg.get('from',{}).get('id');t=msg.get('text','').strip()
 if msg['chat'].get('type')!='private':return
 if ADMIN and str(user)==ADMIN:
  if t=='/admin':
   send(chat,'Администратор. Активный график: '+load()['date']+'\n/upload — загрузить текст или JSON\n/draft — повторить отчёт\n/cancel — отменить черновик\n/archive — история\n/export — текущий JSON\n/channel — текст для канала\n/restore ID — подготовить восстановление');return
  if t=='/upload':put('awaiting','1');send(chat,'Пришлите официальный график одним UTF-8 TXT-файлом, JSON-файлом либо несколькими сообщениями после /begin.');return
  if t=='/begin':put('parts','');put('awaiting','2');send(chat,'Отправляйте текст частями, затем /finish.');return
  if t=='/finish' and get('awaiting')=='2':put('awaiting','0');stage(chat,get('parts') or '');return
  if t=='/cancel':put('draft','');put('awaiting','0');put('parts','');send(chat,'Черновик отменён.');return
  if t=='/draft':
   if not get('draft'):send(chat,'Черновика нет.');return
   x=json.loads(get('draft'));document(chat,'comparison.txt',compare(load(),x['data']));document(chat,'preview.txt',render(x['data']));send(chat,'Подтвердить после сверки: /approve '+x['key']);return
  if t.startswith('/approve '):
   x=json.loads(get('draft') or '{}')
   if t.split()[-1]!=x.get('key'):send(chat,'Неверный код или нет черновика.');return
   old=load();new=validate(x['data']);save_version(new);put('draft','');put('awaiting','0');count,failed=notify_changes(old,new);send(chat,f'График активирован. Уведомления: {count}, ошибок: {failed}. /channel — текст для публикации.');return
  if t=='/archive':send(chat,'Архив:\n'+'\n'.join(f'{i}: {d} ({c})'+(' — активный' if str(i)==get('active') else '') for i,d,c in DB.execute('SELECT id,date,created FROM versions ORDER BY id DESC LIMIT 30')));return
  if t.startswith('/restore '):
   row=DB.execute('SELECT payload FROM versions WHERE id=?',(t.split()[-1],)).fetchone()
   if not row:send(chat,'Версия не найдена.');return
   d=json.loads(row[0]);key=uuid.uuid4().hex[:8];put('draft',json.dumps({'key':key,'data':d},ensure_ascii=False));document(chat,'comparison.txt',compare(load(),d));send(chat,'ВНИМАНИЕ: восстановление может вернуть старую дату. После проверки /approve '+key);return
  if t=='/export':document(chat,'schedule.json',json.dumps(load(),ensure_ascii=False,indent=2));return
  if t=='/channel':
   d=load();send(chat,'⚡ График отключения света: '+d['date']+'\n'+'\n'.join('Группа '+g+': '+s for g,s in d['schedule'].items())+'\nСверяйте адреса и номера домов. Группы условные.\nhttps://t.me/yevpatoria_online');document(chat,'addresses.txt',render(d));return
  if msg.get('document'):
   try:stage(chat,read_document(msg['document']))
   except Exception as e:send(chat,'Не удалось прочитать файл: '+str(e)[:300])
   put('awaiting','0');return
  if get('awaiting')=='2' and t and not t.startswith('/'):
   put('parts',(get('parts') or '')+'\n'+t);send(chat,'Часть добавлена. /finish — завершить.');return
  if get('awaiting')=='1' and t and not t.startswith('/'):
   stage(chat,t);put('awaiting','0');return
 if t=='/id':send(chat,'Ваш Telegram ID: '+str(user));return
 if t.startswith('/start') or t=='/help':send(chat,'Евпатория Онлайн | Свет\nВведите улицу или «улица | населённый пункт», например: Кирова | Евпатория. Бот покажет все группы и номера домов.\n\n/saved Кирова | Евпатория — получать изменения по этой улице\n/stop — отключить уведомления\n\nКанал: https://t.me/yevpatoria_online')
 elif t=='/stop':DB.execute('DELETE FROM subs WHERE chat=?',(chat,));DB.commit();send(chat,'Уведомления отключены.')
 elif t.startswith('/saved '):
  q=t[7:].strip();r=lookup(q);DB.execute('INSERT OR REPLACE INTO subs VALUES (?,?,?)',(chat,q,r));DB.commit();send(chat,'Запрос сохранён. При публикации обновления редактором вы получите новый список.\n\n'+r)
 elif t=='/notify':
  if not ADMIN or str(user)!=ADMIN:return
  count=0
  for c,q,last in DB.execute('SELECT chat,query,last FROM subs').fetchall():
   r=lookup(q)
   if r!=last:
    try:send(c,'Обновление графика:\n'+r);DB.execute('UPDATE subs SET last=? WHERE chat=?',(r,c));DB.commit();count+=1;time.sleep(.1)
    except Exception as e:print('Notification failed:',type(e).__name__,flush=True)
  send(chat,f'Обновления отправлены: {count}.')
 elif t and not t.startswith('/'):send(chat,lookup(t))
if __name__=='__main__':
 offset=0
 while True:
  try:
   for u in api('getUpdates',offset=offset,timeout=45,allowed_updates=['message']):
    offset=u['update_id']+1
    if 'message' in u:
     try:handler(u['message'])
     except Exception as e:print('Handler error:',type(e).__name__,flush=True)
  except Exception as e:print('Polling error:',type(e).__name__,flush=True);time.sleep(5)
