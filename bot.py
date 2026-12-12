"""Telegram bot, Python 3.10+, no external dependencies. Run on your own host."""
import json, os, sqlite3, time, urllib.request, urllib.error, re
from pathlib import Path
import io, uuid
from updates import validate, parse_raw, compare, render, datekey, keys
P=Path(__file__).parent
TOKEN=os.environ['BOT_TOKEN']; ADMIN=os.environ.get('ADMIN_ID',''); BASE='https://api.telegram.org/bot'+TOKEN+'/'
# Railway mounts its persistent volume at /data. Keep the bundled seed data.json
# next to the program; store active versions, drafts and subscriptions on the volume.
STORE=Path(os.environ.get('RAILWAY_VOLUME_MOUNT_PATH') or ('/data' if os.environ.get('RAILWAY_ENVIRONMENT_ID') else str(P)))
if not STORE.is_dir():
 raise RuntimeError('Persistent storage directory is unavailable: '+str(STORE))
print('SQLite storage: '+str(STORE/'subscriptions.sqlite3'),flush=True)
DB=sqlite3.connect(STORE/'subscriptions.sqlite3'); DB.execute('CREATE TABLE IF NOT EXISTS subs(chat INTEGER PRIMARY KEY, query TEXT, last TEXT)'); DB.commit()
DB.execute("CREATE TABLE IF NOT EXISTS versions (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, payload TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP)")
DB.execute("CREATE TABLE IF NOT EXISTS state (k TEXT PRIMARY KEY, v TEXT)")
DB.commit()
def api(method, **params):
 req=urllib.request.Request(BASE+method,data=json.dumps(params).encode(),headers={'Content-Type':'application/json'})
 with urllib.request.urlopen(req,timeout=65) as r:return json.load(r)['result']
MENU={'keyboard':[['🔎 Найти адрес','🏠 Мой график'],['📌 Сохранить адрес','🔔 Уведомления'],['📅 Дата графика','📢 Наш Telegram']],'resize_keyboard':True,'is_persistent':True}
def send(chat,text,menu=False):
 chunks=list(split(text))
 for i,chunk in enumerate(chunks):
  opts={'reply_markup':MENU} if menu and i==len(chunks)-1 else {}
  api('sendMessage',chat_id=chat,text=chunk,disable_web_page_preview=True,**opts)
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
 return lookup(q,d)
def notify_changes(old,new):
 count=0;failed=0
 for c,q,last in DB.execute('SELECT chat,query,last FROM subs').fetchall():
  if signature(old,q)!=signature(new,q):
   try:send(c,'Изменение адресного графика:\n'+lookup(q));count+=1;time.sleep(.12)
   except Exception:failed+=1
  DB.execute('UPDATE subs SET last=? WHERE chat=?',(lookup(q),c));DB.commit()
 return count,failed

def street_key(s):
 s=norm(s).replace('дм.','дм').replace('дмитрия','дм')
 return re.sub(r'^(?:улица|ул\.?|проспект|пр-т|пр\.?|переулок|пер\.?|проезд|п-д|пр-д|тупик|туп\.?|площадь|пл\.?)\s+', '', s).strip()
def house_key(s):
 return re.sub(r'(?<=\d)/(?=[а-я]$)', '', norm(s).replace(' ',''))
HOUSE=r'\d+(?:/?[а-я])?(?:/\d+[а-я]?|/[а-я]|/кор\s*\d+)*'
def query_parts(q):
 parts=q.split('|',1); q=norm(parts[0]); area=norm(parts[1]) if len(parts)>1 else ''
 for place in ('евпатория','заозерное','уютное'):
  if q.startswith(place+' '):area=place;q=q[len(place):].strip();break
  if q.endswith(' '+place):area=place;q=q[:-len(place)].strip();break
 m=re.search(r'\s+(?:д\.?\s*|дом\s+)?('+HOUSE+r')$',q)
 if m:return q[:m.start()].strip(' ,'),house_key(m[1]),area
 return q,'',area
def street_match(q,s):
 q=street_key(q); s=street_key(s)
 names=[s,re.sub(r'\s*\([^)]*\)','',s).strip()]+re.findall(r'\(([^)]*)\)',s)
 return q in names

def house_match(h,raw):
 # 2 = exact or plain numeric range; 1 = possible, requires verification; 0 = absent.
 if not raw:return 1
 raw=norm(raw).replace('–','-').replace('—','-')
 # Exclusions may apply to an entire row; never ignore them.
 exclusions=re.findall(r'кроме\s*(?:д\.?\s*)?([^)]*)',raw)
 for ex in exclusions:
  if any(h==house_key(x) for x in re.findall(HOUSE,ex)):return 0
 raw=re.sub(r'кроме\s*(?:д\.?\s*)?[^)]*(?=\)|$)','',raw)
 # split commas outside parentheses
 tokens=re.split(r',\s*(?![^()]*\))',raw)
 best=0
 for t in tokens:
  note=' '.join(re.findall(r'\(([^)]*)\)',t)); v=re.sub(r'\([^)]*\)','',t).strip(); v=re.sub(r'^д\.?\s*','',v)
  if house_key(v)==h:best=max(best,1 if 'кад' in note else 2);continue
  m=re.fullmatch(r'('+HOUSE+r')\s*-\s*('+HOUSE+r')',v)
  if not m:continue
  lo,hi=map(house_key,m.groups())
  if h in (lo,hi):best=max(best,2);continue
  n=int(re.match(r'\d+',h)[0]); l=int(re.match(r'\d+',lo)[0]); u=int(re.match(r'\d+',hi)[0]);
  if not l<=n<=u:continue
  if 'нечет' in note and n%2==0:continue
  if 'чет' in note and 'нечет' not in note and n%2:continue
  best=max(best,2 if h.isdigit() and lo.isdigit() and hi.isdigit() and not ('частн' in note) else 1)
 return best

def lookup(query,data=None):
 data=data or load(); street,house,area=query_parts(query)
 if len(street)<2:return 'Укажите улицу и номер дома, например: Победы 33.'
 rows=[r for r in data['rows'] if street_match(street,r['street']) and (not area or area in norm(r['area']))]
 # If a numbered street name was mistaken for a house, fall back to exact street.
 if not rows and house:
  street,house=norm(query.split('|')[0]),''
  rows=[r for r in data['rows'] if street_match(street,r['street']) and (not area or area in norm(r['area']))]
 head='⚡ '+data['date']+'\n'+query+'\n'
 if not rows:return head+'Адрес не найден. Это не означает, что отключений нет. Проверьте название улицы.'
 if house:
  matches=[(r,house_match(house,r['houses'])) for r in rows];matches=[(r,k) for r,k in matches if k]
  if not matches:return head+'Номер дома не найден. Это не означает, что отключений нет. Проверьте исходный список:\n'+ '\n'.join(f"{r['area']} • {r['street']}: {r['houses']}" for r in rows)
  groups={(r['area'],r['street'],r['g']) for r,k in matches}
  lines=[]
  for r,k in matches:
   lines.append(f"📍 {r['area']}, {r['street']}, д. {house.upper()}\nГруппа {r['g']}\n"+data['schedule'][r['g']].replace(' · ','\n')+(f"\n⚠️ Возможное совпадение. Сверьте запись: {r['houses']}" if k==1 else ''))
  warning='\n\n⚠️ Найдено несколько вариантов. Уточните населённый пункт/тип улицы или расписание у поставщика.' if len(groups)>1 else ''
  return head+'\n'+'\n\n'.join(dict.fromkeys(lines))+warning+'\n\nГрафик может измениться.'
 if len(rows)>30:return head+'Слишком много совпадений. Уточните населённый пункт и номер дома.'
 return head+'\n'+'\n\n'.join(f"{r['area']} • {r['street']}\nГруппа {r['g']}: {data['schedule'][r['g']]}\n{r['houses'] or 'Номера не указаны'}" for r in rows)+'\n\nВведите улицу и номер дома для точного поиска.'
def normalize_menu(t):
 # Telegram clients may send different emoji or variation selectors.
 label=re.sub(r'^[^\w/]+', '', t).strip()
 label=' '.join(label.split()).casefold()
 for row in MENU['keyboard']:
  for button in row:
   if label==re.sub(r'^[^\w/]+', '', button).strip().casefold():
    return button
 return t

def handler(msg):
 chat=msg['chat']['id'];user=msg.get('from',{}).get('id');t=normalize_menu(msg.get('text','').strip())
 if msg['chat'].get('type')!='private':return
 if ADMIN and str(user)==ADMIN:
  if get('awaiting') in ('1','2') and any(t in row for row in MENU['keyboard']):
   send(chat,'Сначала завершите загрузку графика или отправьте /cancel.');return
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
 if t.startswith('/start') or t=='/help':
  put('ui:'+str(chat),'');send(chat,'⚡ Евпатория Онлайн | Свет\n\nУзнайте график отключения электричества в вашем доме.\n\nНапишите улицу и номер дома: Победы 33 или Кирова 10.\nДля уточнения: Уютное Крылова 15.\n\nИспользуйте меню ниже.\nhttps://t.me/yevpatoria_online',True)
 elif t=='🔎 Найти адрес':
  put('ui:'+str(chat),'');send(chat,'Напишите улицу и номер дома. Например: Победы 33.',True)
 elif t in ('/saved','/my','🏠 Мой график'):
  put('ui:'+str(chat),'');row=DB.execute('SELECT query FROM subs WHERE chat=?',(chat,)).fetchone()
  send(chat,'📌 Сохранённый адрес: '+row[0]+'\n\n'+lookup(row[0]) if row else 'Адрес пока не сохранён. Нажмите «📌 Сохранить адрес» или введите /saved Победы 33.',True)
 elif t=='📌 Сохранить адрес':
  put('ui:'+str(chat),'save');send(chat,'Введите улицу и номер дома для подписки. Например: Кирова 10. Для отмены нажмите «🔎 Найти адрес».',True)
 elif t=='🔔 Уведомления':
  put('ui:'+str(chat),'');row=DB.execute('SELECT query FROM subs WHERE chat=?',(chat,)).fetchone()
  send(chat,('🔔 Уведомления включены для: '+row[0]+'\nЧтобы отключить, отправьте /stop.' if row else '🔕 Уведомления выключены. Нажмите «📌 Сохранить адрес», чтобы подписаться.'),True)
 elif t=='📅 Дата графика':
  put('ui:'+str(chat),'');send(chat,'📅 Активный график: '+load()['date']+'\nЕсли эта дата прошла, ожидайте нового графика.',True)
 elif t=='📢 Наш Telegram':
  put('ui:'+str(chat),'');send(chat,'Новости и актуальные графики: https://t.me/yevpatoria_online',True)
 elif t=='/stop':
  put('ui:'+str(chat),'');DB.execute('DELETE FROM subs WHERE chat=?',(chat,));DB.commit();send(chat,'Уведомления отключены. Сохранённый адрес удалён.',True)
 elif t.startswith('/saved ') or (get('ui:'+str(chat))=='save' and t and not t.startswith('/')):
  q=t[7:].strip() if t.startswith('/saved ') else t
  r=lookup(q);street,house,area=query_parts(q)
  if not house or '📍' not in r:
   send(chat,'Не удалось подтвердить номер дома. Уточните адрес.\n\n'+r,True);return
  DB.execute('INSERT OR REPLACE INTO subs VALUES (?,?,?)',(chat,q,r));DB.commit();put('ui:'+str(chat),'');send(chat,'📌 Адрес сохранён. При изменении графика вы получите уведомление.\n\n'+r,True)
 elif t=='/notify':
  if not ADMIN or str(user)!=ADMIN:return
  count=0
  for c,q,last in DB.execute('SELECT chat,query,last FROM subs').fetchall():
   r=lookup(q)
   if r!=last:
    try:send(c,'Обновление графика:\n'+r);DB.execute('UPDATE subs SET last=? WHERE chat=?',(r,c));DB.commit();count+=1;time.sleep(.1)
    except Exception as e:print('Notification failed:',type(e).__name__,flush=True)
  send(chat,f'Обновления отправлены: {count}.')
 elif t and not t.startswith('/'):send(chat,lookup(t),True)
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
