"""Pesoloan双端素材表现看板模块。
Usage: from creative_dashboard_module import register_creative_dashboard; register_creative_dashboard(app)
参数全部从Render Environment读取；本模块不保存任何凭证。
Example: python creative_dashboard_app.py --port 5050
"""
import os, json, time, calendar, re, threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import requests
import creative_cache_runtime as runtime
from creative_playback import register_playback, video_ids as extract_video_ids
from flask import jsonify, request, Response, send_file

FB_BASE='https://graph.facebook.com/v19.0'
TT_BASE='https://business-api.tiktok.com/open_api/v1.3'
GG_VER='v24'
ADJ_URL='https://automate.adjust.com/reports-service/report'
CACHE={'data':{},'ts':{}}
COLLECT_STATE={}
COLLECT_GUARD=threading.Lock()
TTL=86400  # 月度素材数据缓存24小时；无需实时刷新

def now8(): return datetime.now(timezone(timedelta(hours=8)))
def num(v):
 try:return float(v or 0)
 except:return 0.0
def norm(v): return re.sub(r'[^a-z0-9]+','',str(v or '').lower())
def secure_url(v):
 s=str(v or '').strip()
 return 'https://'+s[7:] if s.startswith('http://') else s
def month_range(month):
 if not re.fullmatch(r'\d{4}-\d{2}',month or ''): month=now8().strftime('%Y-%m')
 y,m=map(int,month.split('-')); last=calendar.monthrange(y,m)[1]
 start=f'{y:04d}-{m:02d}-01'; end=f'{y:04d}-{m:02d}-{last:02d}'
 if month==now8().strftime('%Y-%m'): end=now8().strftime('%Y-%m-%d')
 return start,end

def env_list(name): return [x.strip() for x in os.getenv(name,'').split(',') if x.strip()]
FB_ANDROID_DEFAULT=['1387541973151493','1461810079456801','1480326117580059','2043458276522117','1338744840870824','554870820824463','1763443588125609','4425161567801548','3511882642320376','1654205562363513','1054117987058016','1842012880095946','1071912668521082','1016349321026924','1172024374104199','893146393853948','1082060041158190','2468093726992507','1554822826379992']
FB_IOS_DEFAULT=['826668223504196','485941130935481','1050911951210157','2487386801730510']
def config():
 tt_android=env_list('TT_ADV_IDS') or ([os.getenv('TT_ADV_ID','')] if os.getenv('TT_ADV_ID','') else [])
 tt_ios=env_list('TT_IOS_ADV_IDS') or ([os.getenv('TT_IOS_ADV_ID','')] if os.getenv('TT_IOS_ADV_ID','') else [])
 return {'fb_android':env_list('CREATIVE_FB_ANDROID_IDS') or env_list('FB_ACT_IDS') or FB_ANDROID_DEFAULT,'fb_ios':env_list('CREATIVE_FB_IOS_IDS') or env_list('FB_IOS_ACT_IDS') or FB_IOS_DEFAULT,'tt_android':tt_android,'tt_ios':tt_ios,'gg_android':env_list('GG_CUSTOMER_IDS') or ['3375325268','4223410058'],'gg_ios':env_list('GG_IOS_CUSTOMER_IDS') or ['5716382613']}

def base_row(side,channel,account_id,cid,name,day):
 return {'side':side,'channel':channel,'account_id':str(account_id),'creative_id':str(cid),'creative_name':name or str(cid),'day':day,'format':'unknown','spend':0.0,'impressions':0,'clicks':0,'loans':0,'preview_url':None,'media_url':None,'player_type':None,'download_url':None,'created_time':None,'source_status':'ok','attribution_status':'unmatched'}

def fb_rows(side,acts,start,end):
 out=[]; token=os.getenv('FB_LONG_TOKEN','')
 for act in acts:
  aid=str(act).replace('act_','')
  try:
   r=requests.get(f'{FB_BASE}/act_{aid}/insights',timeout=45,params={'access_token':token,'level':'ad','fields':'ad_id,ad_name,spend,impressions,clicks,date_start','time_increment':1,'time_range':json.dumps({'since':start,'until':end}),'limit':5000})
   if r.status_code!=200: raise RuntimeError(f'HTTP {r.status_code}')
   body=r.json(); rows=body.get('data',[])
   while (body.get('paging') or {}).get('cursors',{}).get('after') and (body.get('paging') or {}).get('next'):
    cursor=body['paging']['cursors']['after']
    r=requests.get(f'{FB_BASE}/act_{aid}/insights',timeout=45,params={'access_token':token,'level':'ad','fields':'ad_id,ad_name,spend,impressions,clicks,date_start','time_increment':1,'time_range':json.dumps({'since':start,'until':end}),'limit':1000,'after':cursor})
    if r.status_code!=200: raise RuntimeError(f'HTTP {r.status_code}')
    body=r.json(); rows.extend(body.get('data',[]))
   adids=list({str(x.get('ad_id')) for x in rows if x.get('ad_id')})
   meta={}
   for i in range(0,len(adids),50):
    q=requests.get(FB_BASE,timeout=45,params={'access_token':token,'ids':','.join(adids[i:i+50]),'fields':'name,created_time,creative{id,name,thumbnail_url,image_url,object_type,video_id,object_story_spec,asset_feed_spec}'})
    if q.status_code==200: meta.update(q.json())
   video_meta={}; video_ids=sorted({str(vid) for v in meta.values() for vid in extract_video_ids((v or {}).get('creative') or {})})
   for i in range(0,len(video_ids),50):
    try:
     vr=requests.get(FB_BASE,timeout=12,params={'access_token':token,'ids':','.join(video_ids[i:i+50]),'fields':'picture,thumbnails.limit(12){uri,width,height,is_preferred}'})
     if vr.status_code==200: video_meta.update(vr.json())
    except (requests.RequestException,ValueError): pass
   for x in rows:
    adid=str(x.get('ad_id','')); m=meta.get(adid,{}) or {}; c=m.get('creative') or {}; cid=str(c.get('id') or adid); vid=str(c.get('video_id') or next(iter(extract_video_ids(c)),'')); vm=video_meta.get(vid,{})
    z=base_row(side,'facebook',aid,cid,c.get('name') or x.get('ad_name'),x.get('date_start')); typ=str(c.get('object_type','')).upper(); is_video=bool(vid or 'VIDEO' in typ)
    thumbs=[t for t in (vm.get('thumbnails') or {}).get('data',[]) if t.get('uri')]; thumb=max(thumbs,key=lambda t:(bool(t.get('is_preferred')),num(t.get('width'))*num(t.get('height'))),default={})
    cover=secure_url((thumb.get('uri') or vm.get('picture') or c.get('thumbnail_url')) if is_video else (c.get('thumbnail_url') or c.get('image_url')))
    z.update(spend=round(num(x.get('spend')),2),impressions=int(num(x.get('impressions'))),clicks=int(num(x.get('clicks'))),format='video' if is_video else 'image',preview_url=cover,thumbnail_width=thumb.get('width'),thumbnail_height=thumb.get('height'),created_time=m.get('created_time'),ad_id=adid,video_id=vid,video_ids=extract_video_ids(c)); out.append(z)
  except Exception as e: out.append({'side':side,'channel':'facebook','account_id':aid,'source_status':'error','source_error':str(e)[:120]})
 return out

def date_chunks(start,end,days=30):
 cur=datetime.strptime(start,'%Y-%m-%d').date(); stop=datetime.strptime(end,'%Y-%m-%d').date(); out=[]
 while cur<=stop:
  chunk_end=min(cur+timedelta(days=days-1),stop); out.append((cur.isoformat(),chunk_end.isoformat())); cur=chunk_end+timedelta(days=1)
 return out

def tt_rows(side,adv,start,end):
 if not adv:return []
 out=[]; token=os.getenv('TT_ACCESS_TOKEN',''); headers={'Access-Token':token}
 try:
  rows=[]
  for chunk_start,chunk_end in date_chunks(start,end,30):
   page=1
   while True:
    r=requests.get(f'{TT_BASE}/report/integrated/get/',headers=headers,timeout=45,params={'advertiser_id':adv,'report_type':'BASIC','data_level':'AUCTION_AD','dimensions':json.dumps(['ad_id','stat_time_day']),'metrics':json.dumps(['ad_name','spend','impressions','clicks']),'start_date':chunk_start,'end_date':chunk_end,'page_size':1000,'page':page})
    d=r.json()
    if d.get('code')!=0: raise RuntimeError(f"code {d.get('code')}: {d.get('message','')}")
    batch=(d.get('data') or {}).get('list',[]); rows.extend(batch); info=(d.get('data') or {}).get('page_info') or {}
    total_page=int(info.get('total_page') or 0)
    if not batch or len(batch)<1000 or (total_page and page>=total_page): break
    page+=1
  ids=list({str((x.get('dimensions') or {}).get('ad_id')) for x in rows})
  meta={}
  for i in range(0,len(ids),100):
   q=requests.get(f'{TT_BASE}/ad/get/',headers=headers,timeout=45,params={'advertiser_id':adv,'filtering':json.dumps({'ad_ids':ids[i:i+100]}),'fields':json.dumps(['ad_id','ad_name','create_time','image_ids','video_id']),'page_size':100})
   if q.json().get('code')==0:
    for a in (q.json().get('data') or {}).get('list',[]): meta[str(a.get('ad_id'))]=a
  video_ids=list({str(a.get('video_id')) for a in meta.values() if a.get('video_id')}); video_meta={}
  # TikTok官方限制：/file/video/ad/info 每次最多60个video_ids。
  for i in range(0,len(video_ids),60):
   try:
    vq=requests.get(f'{TT_BASE}/file/video/ad/info/',headers=headers,timeout=12,params={'advertiser_id':adv,'video_ids':json.dumps(video_ids[i:i+60])}); vd=vq.json()
    if vd.get('code')==0:
     for v in (vd.get('data') or {}).get('list',[]): video_meta[str(v.get('video_id'))]=v
   except (requests.RequestException,ValueError): pass
  image_ids=sorted({str(i) for a in meta.values() if not a.get('video_id') for i in (a.get('image_ids') or []) if i}); image_meta={}
  for i in range(0,len(image_ids),50):
   try:
    iq=requests.get(f'{TT_BASE}/file/image/ad/info/',headers=headers,timeout=12,params={'advertiser_id':adv,'image_ids':json.dumps(image_ids[i:i+50])}); jd=iq.json()
    if jd.get('code')==0:
     for v in (jd.get('data') or {}).get('list',[]): image_meta[str(v.get('image_id'))]=v
   except (requests.RequestException,ValueError): pass
  for x in rows:
   dim=x.get('dimensions') or {}; m=x.get('metrics') or {}; cid=str(dim.get('ad_id','')); a=meta.get(cid,{}); vid=str(a.get('video_id') or ''); vm=video_meta.get(vid,{}); images=a.get('image_ids') or []; is_video=bool(vid)
   asset=vm if is_video else (image_meta.get(str(images[0]),{}) if images else {});
   cover=secure_url((asset.get('video_cover_url') or asset.get('cover_url') or asset.get('poster_url') or a.get('video_cover_url')) if is_video else (asset.get('image_url') or asset.get('preview_url') or a.get('image_url')))
   z=base_row(side,'tiktok',adv,cid,a.get('ad_name') or m.get('ad_name'),str(dim.get('stat_time_day',''))[:10]); z.update(spend=round(num(m.get('spend')),2),impressions=int(num(m.get('impressions'))),clicks=int(num(m.get('clicks'))),format='video' if is_video else 'image',preview_url=cover,thumbnail_width=asset.get('width') or asset.get('video_width'),thumbnail_height=asset.get('height') or asset.get('video_height'),created_time=a.get('create_time'),image_ids=images,video_id=vid); out.append(z)
 except Exception as e: out.append({'side':side,'channel':'tiktok','account_id':adv,'source_status':'error','source_error':str(e)[:120]})
 return out

def gg_token():
 try:
  r=requests.post('https://oauth2.googleapis.com/token',timeout=20,data={'client_id':os.getenv('GG_CLIENT_ID',''),'client_secret':os.getenv('GG_CLIENT_SECRET',''),'refresh_token':os.getenv('GG_REFRESH_TOKEN',''),'grant_type':'refresh_token'}); return r.json().get('access_token','')
 except:return ''
def gg_rows(customers,start,end,side='android'):
 out=[]; token=gg_token(); headers={'Authorization':f'Bearer {token}','developer-token':os.getenv('GG_DEVELOPER_TOKEN',''),'login-customer-id':os.getenv('GG_MCC_ID',''),'Content-Type':'application/json'}
 q=f"SELECT customer.id, ad_group_ad.ad.id, asset.id, asset.name, asset.type, asset.image_asset.full_size.url, asset.youtube_video_asset.youtube_video_id, segments.date, metrics.cost_micros, metrics.impressions, metrics.clicks FROM ad_group_ad_asset_view WHERE segments.date BETWEEN '{start}' AND '{end}' AND metrics.cost_micros > 0"
 for cid in customers:
  try:
   r=requests.post(f'https://googleads.googleapis.com/{GG_VER}/customers/{cid}/googleAds:searchStream',headers=headers,json={'query':q},timeout=50)
   if r.status_code!=200: raise RuntimeError(f'HTTP {r.status_code}')
   batches=r.json() if isinstance(r.json(),list) else [r.json()]
   for b in batches:
    for x in b.get('results',[]):
     ad=x.get('adGroupAd',{}).get('ad',{}); asset=x.get('asset',{}); met=x.get('metrics',{}); seg=x.get('segments',{}); aid=str(ad.get('id','')); cid2=str(asset.get('id') or aid); typ=str(asset.get('type','')).upper()
     image=((asset.get('imageAsset') or {}).get('fullSize') or {}).get('url'); video=(asset.get('youtubeVideoAsset') or {}).get('youtubeVideoId')
     # ad_group_ad_asset_view也会返回标题、描述等文字Asset；素材看板只允许真实图片/视频。
     if not image and not video: continue
     preview=image or f'https://i.ytimg.com/vi/{video}/hqdefault.jpg'; fmt='video' if video else 'image'
     z=base_row(side,'google',cid,cid2,asset.get('name') or cid2,seg.get('date')); z.update(spend=round(num(met.get('costMicros'))/1e6,2),impressions=int(num(met.get('impressions'))),clicks=int(num(met.get('clicks'))),format=fmt,preview_url=preview,ad_id=aid,video_id=video,thumbnail_size_note='YouTube供图比例，视频原始尺寸未核验' if video else None); out.append(z)
  except Exception as e: out.append({'side':side,'channel':'google','account_id':cid,'source_status':'error','source_error':str(e)[:120]})
 return out

def adjust_rows(side,start,end):
 token=os.getenv('ADJUST_APP_TOKEN' if side=='android' else 'IOS_ADJUST_APP_TOKEN',''); user=os.getenv('ADJUST_USER_TOKEN','')
 if not token or not user:return [],'missing adjust credentials'
 try:
  params={'app_token__in':token,'date_period':f'{start}:{end}','dimensions':'channel,campaign_network,adgroup_network,creative_network,day','metrics':'attribution_clicks,loan_success_events','utc_offset':'+08:00','attribution_source':'first','reattributed':'all','full_data':'true'}
  r=requests.get(ADJ_URL,headers={'Authorization':f'Bearer {user}'},params=params,timeout=60); r.raise_for_status(); return r.json().get('rows',[]),None
 except Exception as e:return [],str(e)[:120]

def channel_key(v):
 s=str(v or '').lower()
 if 'facebook' in s or 'meta' in s:return 'facebook'
 if 'google' in s:return 'google'
 if 'tiktok' in s:return 'tiktok'
 return s

def merge_adjust(rows,adj):
 idx=defaultdict(lambda:{'clicks':0,'loans':0})
 for a in adj:
  key=(channel_key(a.get('channel')),norm(a.get('creative_network')),str(a.get('day',''))[:10]); idx[key]['clicks']+=int(num(a.get('attribution_clicks'))); idx[key]['loans']+=int(num(a.get('loan_success_events')))
 for x in rows:
  if x.get('source_status')!='ok':continue
  k=(x['channel'],norm(x.get('creative_name')),x['day']); a=idx.get(k)
  if a:
   x['attribution_clicks']=a['clicks']; x['loans']=a['loans']; x['attribution_status']='matched'
 return rows

def aggregate(rows,month):
 good=[x for x in rows if x.get('source_status')=='ok']; errors=[x for x in rows if x.get('source_status')!='ok']; groups={}
 for x in good:
  k=(x['side'],x['channel'],x['account_id'],x['creative_id']); g=groups.setdefault(k,{z:x.get(z) for z in ['side','channel','account_id','creative_id','creative_name','format','preview_url','media_url','player_type','download_url','created_time','attribution_status','video_id','video_ids','ad_id','thumbnail_width','thumbnail_height','thumbnail_size_note']}); g.setdefault('daily',{}); d=g['daily'].setdefault(x['day'],{'spend':0,'impressions':0,'clicks':0,'loans':0,'attribution_clicks':0});
  for f in d:d[f]+=num(x.get(f))
 out=[]
 for g in groups.values():
  ds=g['daily']; md={d:v for d,v in ds.items() if d.startswith(month)}; g['spend']=round(sum(v['spend'] for v in md.values()),2); g['impressions']=int(sum(v['impressions'] for v in md.values())); g['clicks']=int(sum(v['clicks'] for v in md.values())); g['loans']=int(sum(v['loans'] for v in md.values())); ac=int(sum(v['attribution_clicks'] for v in md.values())); g['ctr']=round(g['clicks']/g['impressions']*100,2) if g['impressions'] else None; g['cr']=round(g['loans']/ac*100,2) if ac else None; g['cps']=round(g['spend']/g['loans'],2) if g['loans'] else None; g['first_spend_date']=min(ds) if ds else None; g['is_new']=bool(g['first_spend_date'] and g['first_spend_date'].startswith(month)); out.append(g)
 rank=defaultdict(list)
 for g in out:rank[(g['side'],g['channel'],g['format'])].append(g)
 for arr in rank.values():
  for i,g in enumerate(sorted(arr,key=lambda x:-x['spend']),1):g['month_rank']=i
 _,month_end=month_range(month); end_date=datetime.strptime(month_end,'%Y-%m-%d').date(); anchor=now8().date() if month==now8().strftime('%Y-%m') else end_date+timedelta(days=1); last=[(anchor-timedelta(days=i)).isoformat() for i in range(1,4)]; prev=[(anchor-timedelta(days=i)).isoformat() for i in range(4,7)]
 for g in out:
  a=sum(g['daily'].get(d,{}).get('spend',0) for d in last); b=sum(g['daily'].get(d,{}).get('spend',0) for d in prev); growth=((a/3)/(b/3)-1)*100 if b>0 else (999 if a>0 else 0); g['recent3_spend']=round(a,2); g['previous3_spend']=round(b,2); g['spend_growth_pct']=round(growth,2); g['is_surge']=growth>=50 and a>=50 and g.get('month_rank',999)<=10; g['daily']={d:v for d,v in g['daily'].items() if d.startswith(month)}
 # 月度主看板返回所选月份全部有消耗素材；Top 10仅用于排名和“消耗蹿升”条件。
 out=[g for g in out if g.get('spend',0)>0]
 out.sort(key=lambda x:-x['spend']); return out,errors

def collect(month):
 start,end=month_range(month); pool=os.getenv('CREATIVE_POOL_START','2026-06-01'); history=os.getenv('CREATIVE_HISTORY_SCAN','0')=='1'; query_start=pool if history else start; cfg=config(); rows=[]; adj={}
 jobs=[]
 for aid in cfg['fb_android']: jobs.append(('rows',fb_rows,('android',[aid],query_start,end)))
 for aid in cfg['fb_ios']: jobs.append(('rows',fb_rows,('ios',[aid],query_start,end)))
 for aid in cfg['tt_android']: jobs.append(('rows',tt_rows,('android',aid,query_start,end)))
 for aid in cfg['tt_ios']: jobs.append(('rows',tt_rows,('ios',aid,query_start,end)))
 jobs += [('rows',gg_rows,(cfg['gg_android'],query_start,end,'android')),('rows',gg_rows,(cfg['gg_ios'],query_start,end,'ios')),('adj_android',adjust_rows,('android',start,end)),('adj_ios',adjust_rows,('ios',start,end))]
 runtime.progress(month,0,len(jobs),'开始按账户读取')
 with ThreadPoolExecutor(max_workers=4) as ex:
  futures={ex.submit(runtime.checkpoint,month,kind+':'+fn.__name__,fn,args):(kind,fn.__name__) for kind,fn,args in jobs}
  done=0
  for f in as_completed(futures):
   kind,source=futures[f]; done+=1
   runtime.progress(month,done,len(jobs),source)
   try:
    value=f.result()
    if kind=='rows': rows.extend(value or [])
    else: adj[kind]=value
   except Exception as e:
    if kind=='rows': rows.append({'side':'unknown','channel':'unknown','source_status':'error','source_error':str(e)[:120]})
    else: adj[kind]=([],str(e)[:120])
 aa,ae=adj.get('adj_android',([], 'adjust android timeout')); ia,ie=adj.get('adj_ios',([], 'adjust ios timeout')); rows=merge_adjust([x for x in rows if x.get('side')=='android'],aa)+merge_adjust([x for x in rows if x.get('side')=='ios'],ia)+[x for x in rows if x.get('side') not in ('android','ios')]
 items,errors=aggregate(rows,month)
 if not history:
  for item in items:
   item['is_new']=False; item['first_spend_date']=None; item['first_spend_status']='history_not_verified'
 errors += ([{'side':'android','channel':'adjust','source_status':'error','source_error':ae}] if ae else []) + ([{'side':'ios','channel':'adjust','source_status':'error','source_error':ie}] if ie else [])
 trend=defaultdict(lambda:{'spend':0,'impressions':0,'clicks':0,'loans':0})
 for x in items:
  for d,v in x['daily'].items():
   if d.startswith(month):
    for f in trend[d]:trend[d][f]+=v.get(f,0)
 active=[x for x in items if x['spend']>0]
 summary={'creatives':len(active),'new_creatives':sum(x['is_new'] for x in active),'surge_creatives':sum(x['is_surge'] for x in active),'spend':round(sum(x['spend'] for x in active),2),'loans':sum(x['loans'] for x in active),'source_errors':len(errors)}; summary['cps']=round(summary['spend']/summary['loans'],2) if summary['loans'] else None
 return {'ok':True,'month':month,'range':{'start':start,'end':end,'pool_start':pool},'currency':'USD','scope':{'history_verified':history,'query_start':query_start,'mode':'all_spend_creatives','group_by':['side','channel','format'],'rank_metric':'spend','surge_requires_top10':True},'data_time':now8().isoformat(),'summary':summary,'trend':dict(sorted(trend.items())),'items':items,'errors':errors}

def collect_in_background(month):
 try:
  payload=collect(month); CACHE['data'][month]=payload; CACHE['ts'][month]=time.time()
  with COLLECT_GUARD: COLLECT_STATE[month]={'status':'completed','started_at':COLLECT_STATE.get(month,{}).get('started_at'),'finished_at':now8().isoformat(),'error':None}
 except Exception as e:
  with COLLECT_GUARD: COLLECT_STATE[month]={'status':'failed','started_at':COLLECT_STATE.get(month,{}).get('started_at'),'finished_at':now8().isoformat(),'error':str(e)[:160]}

def resolve_facebook_ad(account_id,ad_id):
 allowed=set(config()['fb_android']+config()['fb_ios'])
 if account_id not in allowed or not re.fullmatch(r'\d+',ad_id): return {'ok':False,'error':'invalid account_id or ad_id'}
 token=os.getenv('FB_LONG_TOKEN','')
 try:
  r=requests.get(f'{FB_BASE}/{ad_id}',timeout=30,params={'access_token':token,'fields':'id,name,account_id,creative{id,name,thumbnail_url,image_url,object_type,video_id,object_story_spec,asset_feed_spec}'})
  body=r.json()
  if r.status_code!=200 or body.get('error'): return {'ok':False,'error':'facebook ad lookup failed'}
  returned_account=str(body.get('account_id') or '').replace('act_','')
  if returned_account and returned_account!=account_id: return {'ok':False,'error':'facebook account mismatch'}
  creative=body.get('creative') or {}; video_id=str(creative.get('video_id') or '')
  preview=secure_url(creative.get('thumbnail_url') or creative.get('image_url')); media=''; player='image'
  if video_id:
   vr=requests.get(f'{FB_BASE}/{video_id}',timeout=30,params={'access_token':token,'fields':'source,picture,permalink_url'})
   vd=vr.json() if vr.status_code==200 else {}
   media=secure_url(vd.get('source')); preview=secure_url(vd.get('picture') or preview); player='video'
  else: media=secure_url(creative.get('image_url') or preview)
  return {'ok':bool(media or preview),'platform':'facebook','account_id':account_id,'ad_id':ad_id,'creative_id':str(creative.get('id') or ''),'creative_name':creative.get('name') or body.get('name') or ad_id,'video_id':video_id,'format':'video' if video_id else 'image','preview_url':preview,'media_url':media,'player_type':player,'error':None if (media or preview) else 'media unavailable'}
 except Exception:return {'ok':False,'platform':'facebook','account_id':account_id,'ad_id':ad_id,'error':'facebook lookup exception'}

def _tt_video_result(account_id,material_id,name,v):
 video_id=str(v.get('video_id') or v.get('id') or '')
 preview=secure_url(v.get('video_cover_url') or v.get('cover_url') or v.get('poster_url'))
 media=secure_url(v.get('preview_url') or v.get('play_url') or v.get('video_url'))
 return {'ok':bool(video_id and (media or preview)),'platform':'tiktok','account_id':account_id,'material_id':material_id,'creative_name':v.get('video_name') or v.get('file_name') or v.get('name') or name or material_id,'video_id':video_id,'format':'video','preview_url':preview,'media_url':media,'player_type':'video','error':None if (media or preview) else 'media unavailable'}

def resolve_tiktok_material(account_id,material_id,name=''):
 allowed=set(config()['tt_android']+config()['tt_ios'])
 if account_id not in allowed or not re.fullmatch(r'[A-Za-z0-9_-]+',material_id): return {'ok':False,'error':'invalid account_id or material_id'}
 headers={'Access-Token':os.getenv('TT_ACCESS_TOKEN','')}; target=norm(name)
 try:
  direct=requests.get(f'{TT_BASE}/file/video/ad/info/',headers=headers,timeout=30,params={'advertiser_id':account_id,'video_ids':json.dumps([material_id])}).json()
  direct_rows=(direct.get('data') or {}).get('list',[]) if direct.get('code')==0 else []
  if direct_rows:return _tt_video_result(account_id,material_id,name,direct_rows[0])
  # 素材后台ID不一定等于video_id；在该广告账户的视频库中按ID或完整名称映射。
  page=1; matched=None
  while page<=50 and not matched:
   sr=requests.get(f'{TT_BASE}/file/video/ad/search/',headers=headers,timeout=30,params={'advertiser_id':account_id,'page':page,'page_size':100}).json()
   if sr.get('code')!=0: break
   data=sr.get('data') or {}; rows=data.get('list') or data.get('videos') or []
   for v in rows:
    vid=str(v.get('video_id') or v.get('id') or '')
    vn=norm(v.get('video_name') or v.get('file_name') or v.get('name'))
    if vid==material_id or (target and vn==target): matched=v; break
   info=data.get('page_info') or {}; total=int(info.get('total_page') or 0)
   if not rows or len(rows)<100 or (total and page>=total): break
   page+=1
  if matched:
   vid=str(matched.get('video_id') or matched.get('id') or '')
   info=requests.get(f'{TT_BASE}/file/video/ad/info/',headers=headers,timeout=30,params={'advertiser_id':account_id,'video_ids':json.dumps([vid])}).json()
   rows=(info.get('data') or {}).get('list',[]) if info.get('code')==0 else []
   return _tt_video_result(account_id,material_id,name,rows[0] if rows else matched)
  # 最后仅扫描本账户广告元数据，用广告名映射真实video_id；不读取报表或整月数据。
  page=1
  while page<=50:
   ar=requests.get(f'{TT_BASE}/ad/get/',headers=headers,timeout=30,params={'advertiser_id':account_id,'fields':json.dumps(['ad_id','ad_name','video_id']),'page':page,'page_size':100}).json()
   if ar.get('code')!=0: break
   data=ar.get('data') or {}; rows=data.get('list') or []
   for a in rows:
    if str(a.get('video_id') or '')==material_id or (target and norm(a.get('ad_name'))==target):
     vid=str(a.get('video_id') or '')
     info=requests.get(f'{TT_BASE}/file/video/ad/info/',headers=headers,timeout=30,params={'advertiser_id':account_id,'video_ids':json.dumps([vid])}).json()
     videos=(info.get('data') or {}).get('list',[]) if info.get('code')==0 else []
     return _tt_video_result(account_id,material_id,name,videos[0] if videos else {'video_id':vid,'video_name':a.get('ad_name')})
   info=data.get('page_info') or {}; total=int(info.get('total_page') or 0)
   if not rows or len(rows)<100 or (total and page>=total): break
   page+=1
  return {'ok':False,'platform':'tiktok','account_id':account_id,'material_id':material_id,'error':'specified material not found in advertiser'}
 except Exception:return {'ok':False,'platform':'tiktok','account_id':account_id,'material_id':material_id,'error':'tiktok lookup exception'}

def register_creative_dashboard(app):
 register_playback(app, config, FB_BASE, TT_BASE)
 @app.route('/creative-dashboard')
 def creative_page():
  path=os.path.join(os.path.dirname(__file__),'creative_dashboard.html'); return Response(open(path,encoding='utf-8').read(),mimetype='text/html')
 @app.route('/dashboard-api/creative-performance')
 def creative_api():
  month=request.args.get('month') or now8().strftime('%Y-%m')
  try:
   if not re.fullmatch(r'\d{4}-\d{2}',month): raise ValueError()
   month_range(month)
  except ValueError: return jsonify({'ok':False,'error':'invalid month'}),400
  hit=runtime.read('result:fb-parser-v3:'+month)
  if hit:
   resp=jsonify({**hit,'cached':True,'status':'partial' if hit.get('errors') else 'completed'}); resp.headers['Cache-Control']='no-store'; return resp
  runtime.launch(month,collect)
  resp=jsonify({'ok':True,'month':month,**runtime.status(month)}); resp.status_code=202; resp.headers['Cache-Control']='no-store'; resp.headers['Retry-After']='15'; return resp
 @app.route('/dashboard-api/creative-performance-status')
 def creative_status():
  month=request.args.get('month') or now8().strftime('%Y-%m')
  if not re.fullmatch(r'\d{4}-\d{2}',month): return jsonify({'ok':False,'error':'invalid month'}),400
  resp=jsonify({'ok':True,'month':month,**runtime.status(month)}); resp.headers['Cache-Control']='no-store'; return resp
 @app.route('/august-top-creatives')
 def august_top_creatives_page():
  path=os.path.join(os.path.dirname(__file__),'august_top_creatives.html')
  if not os.path.exists(path): return jsonify({'ok':False,'error':'report file unavailable'}),404
  return Response(open(path,encoding='utf-8').read(),mimetype='text/html')

 @app.route('/august-top-creatives/assets/fb_top3.png')
 def august_top_creatives_fb_top3():
  path=os.path.join(os.path.dirname(__file__),'fb_top3.png')
  if not os.path.exists(path): return jsonify({'ok':False,'error':'asset file unavailable'}),404
  return send_file(path,mimetype='image/png',max_age=86400)

 @app.route('/dashboard-api/specified-creatives',methods=['POST'])
 def specified_creatives():
  body=request.get_json(silent=True) or {}; specs=body.get('items') or []
  if not isinstance(specs,list) or not specs or len(specs)>30: return jsonify({'ok':False,'error':'items must contain 1-30 records'}),400
  jobs=[]
  for i,s in enumerate(specs):
   if not isinstance(s,dict): continue
   platform=str(s.get('platform') or '').lower(); account=str(s.get('account_id') or '')
   if platform=='facebook': jobs.append((i,resolve_facebook_ad,(account,str(s.get('ad_id') or ''))))
   elif platform=='tiktok': jobs.append((i,resolve_tiktok_material,(account,str(s.get('material_id') or ''),str(s.get('name') or ''))))
  results=[]
  with ThreadPoolExecutor(max_workers=min(8,max(1,len(jobs)))) as ex:
   futures={ex.submit(fn,*args):idx for idx,fn,args in jobs}
   for f in as_completed(futures):
    idx=futures[f]
    try: result=f.result()
    except Exception: result={'ok':False,'error':'specified creative lookup failed'}
    result['request_index']=idx; results.append(result)
  results.sort(key=lambda x:x.get('request_index',999))
  resp=jsonify({'ok':True,'data_time':now8().isoformat(),'items':results}); resp.headers['Cache-Control']='no-store'; return resp

 @app.route('/dashboard-api/tiktok-video-url')
 def tiktok_video_url():
  advertiser_id=str(request.args.get('account_id') or '')
  video_id=str(request.args.get('video_id') or '')
  allowed=set(config()['tt_android']+config()['tt_ios'])
  if advertiser_id not in allowed or not re.fullmatch(r'[A-Za-z0-9_-]+',video_id):
   return jsonify({'ok':False,'error':'invalid account_id or video_id'}),400
  try:
   r=requests.get(f'{TT_BASE}/file/video/ad/info/',headers={'Access-Token':os.getenv('TT_ACCESS_TOKEN','')},timeout=30,params={'advertiser_id':advertiser_id,'video_ids':json.dumps([video_id])})
   body=r.json()
   if body.get('code')!=0:return jsonify({'ok':False,'error':f"tiktok code {body.get('code')}"}),502
   rows=(body.get('data') or {}).get('list',[]); v=rows[0] if rows else {}
   cover=secure_url(v.get('video_cover_url') or v.get('cover_url') or v.get('poster_url'))
   media=secure_url(v.get('preview_url') or v.get('play_url') or v.get('video_url'))
   if not media:return jsonify({'ok':False,'error':'playable url unavailable'}),404
   resp=jsonify({'ok':True,'media_url':media,'preview_url':cover}); resp.headers['Cache-Control']='no-store'; return resp
  except Exception:return jsonify({'ok':False,'error':'tiktok video refresh failed'}),502
