import json,re,datetime,collections
MONTHS='января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split()
def datekey(value):
 m=re.search(r'(\d{1,2})\s+('+'|'.join(MONTHS)+r')\s+(\d{4})',value.lower())
 if not m: raise ValueError('Дата должна содержать день, месяц и год, например 13 декабря 2026')
 return datetime.date(int(m[3]),MONTHS.index(m[2])+1,int(m[1])).isoformat()
def norm(s):return re.sub(r'\s+',' ',s.lower().replace('ё','е').replace('металлистов','металистов')).strip()
def validate(d):
 datekey(d['date']); assert isinstance(d['rows'],list) and d['rows'], 'Нет адресов'
 for g,s in d['schedule'].items():
  intervals=re.findall(r'(\d\d):(\d\d)\s*[-–—]\s*(\d\d):(\d\d)',s)
  if not intervals:raise ValueError('Нет времени в группе '+g)
  prev=-1
  for h,m,H,M in intervals:
   a,b=int(h)*60+int(m),int(H)*60+int(M)
   if int(m)>59 or int(M)>59 or not 0<=a<b<=1440 or a<prev:raise ValueError('Некорректное время: '+s)
   prev=b
  if re.sub(r'\d\d:\d\d\s*[-–—]\s*\d\d:\d\d|[ ·;,\n]','',s):raise ValueError('Лишний текст в расписании')
 for r in d['rows']:
  if r['g'] not in d['schedule'] or not r['area'].strip() or not r['street'].strip():raise ValueError('Неполный адрес: '+str(r))
  if not all(isinstance(r[k],str) for k in ('g','area','street','houses')):raise ValueError('Неверный формат адреса')
 return d
# Official-style text: preserve chunks as written, do not infer range semantics.
def parse_raw(raw):
 raw=raw.replace('\u00a0',' ').replace('\r',''); dates=list(dict.fromkeys(re.findall(r'\d{1,2}\s+(?:'+'|'.join(MONTHS)+r')\s+\d{4}',raw.lower())))
 if len(dates)!=1:raise ValueError('Нужен график только на одну явно указанную дату')
 group=re.compile(r'(?im)^\s*с\s+\d{1,2}[:\-]\d{2}\s+до\s+\d{1,2}[:\-]\d{2}[^\n]*$')
 blocks=list(group.finditer(raw));
 if not blocks:raise ValueError('Не найдены строки «с 03:00 до 06:00…»')
 d={'date':dates[0],'schedule':{},'rows':[],'source':raw}; warnings=[]
 area_re=re.compile(r'(?i)(?:^|\n)\s*(г\.\s*Евпатория|пгт\.?\s*Заоз[её]рное|Сакский район\s*\(с\.\s*Уютное\)|СПК\s*[«"“][^»"”]+[»"”]|Уютненский с/с кадастровые номера)\s*:\s*')
 prefix=r'(?:ул\.?|пер\.?|п-д|пр-д|пр-т|пр\.?|туп\.?|пл\.?|тер\.?|проулок|шоссе|в/ч|СНТ|СПК|ТСН|микрорайоны?|участок|Черноморское шоссе|Мойнако Ривьера)'
 for i,b in enumerate(blocks):
  g=str(i+1); times=re.findall(r'с\s+(\d{1,2})[:\-](\d{2})\s+до\s+(\d{1,2})[:\-](\d{2})',b.group(),re.I)
  d['schedule'][g]=' · '.join(f'{int(h):02}:{m}–{int(H):02}:{M}' for h,m,H,M in times)
  body=raw[b.end():blocks[i+1].start() if i+1<len(blocks) else len(raw)]
  areas=list(area_re.finditer(body));
  if not areas or body[:areas[0].start()].strip():raise ValueError('Не распознан населённый пункт в группе '+g)
  for j,a in enumerate(areas):
   area=a[1]; area=re.sub(r'^г\.\s*','',area);area=re.sub(r'^пгт\.?\s*','',area);area=area.replace('Сакский район (с. Уютное)','Уютное')
   content=body[a.end():areas[j+1].start() if j+1<len(areas) else len(body)].strip(' \n,;')
   if 'кадастровые номера' in area:
    d['rows'].append(dict(g=g,area=area,street='Кадастровые номера',houses=content));continue
   chunks=re.split(r',\s*(?='+prefix+r'(?:\s|\.|[«"“]|$))',content,flags=re.I)
   for c in chunks:
    c=c.strip(' \n,;');
    if not c:continue
    m=re.search(r'(?:\s*,\s*|\s+)(?:д\.|дом\s+)\s*(?=\d)',c,re.I)
    if m:street,houses=c[:m.start()].strip(' ,'),c[m.end():].strip()
    else:street,houses=c,'';warnings.append(f'Группа {g}, {area}: проверить запись без явного «д.»: {c}')
    if '\n' in c or re.search(r'\b(?:ул\.|пер\.)',houses):warnings.append(f'Группа {g}: возможная склейка адресов: {c}')
    d['rows'].append(dict(g=g,area=area,street=street,houses=houses))
 d['warnings']=warnings
 return validate(d)
def keys(d):
 result=collections.defaultdict(set)
 for r in d['rows']:
  result[(norm(r['area']),norm(r['street']))].add((r['houses'],d['schedule'][r['g']]))
 return result
def compare(old,new):
 a,b=keys(old),keys(new); added=sorted(b.keys()-a.keys());removed=sorted(a.keys()-b.keys());changed=sorted(k for k in a.keys()&b.keys() if a[k]!=b[k]); lines=[f"Сравнение: {old['date']} → {new['date']}",f'Новых адресов: {len(added)}; отсутствуют в новом списке: {len(removed)}; изменены записи: {len(changed)}.','Сравнение по строкам адресов, не по отдельным домам.','']
 for k in added+removed+changed:
  lines.append(('ДОБАВЛЕН' if k in added else 'НЕТ В НОВОМ СПИСКЕ' if k in removed else 'ИЗМЕНЁН')+': '+ ' / '.join(k))
  for title,src in [('Было',a),('Стало',b)]:
   for h,s in sorted(src.get(k,[])):lines.append(f'  {title}: {h} | {s}')
  lines.append('')
 for k,v in b.items():
  if len({s for h,s in v})>1:lines.append('Проверить распределение домов между графиками: '+' / '.join(k))
 lines+=['','Предупреждения импорта:']+new.get('warnings',[])
 return '\n'.join(lines)
def render(d):
 return '\n'.join([d['date']]+[f"{r['g']} | {r['area']} | {r['street']} | {r['houses']} | {d['schedule'][r['g']]}" for r in d['rows']])
