#!/usr/bin/env python3
"""Kora Stories public-stats collector v1 (stdlib only). Public data only: no OAuth, no private analytics.
Writes data/data.json for the dashboard page. Adapter result:
{'ok': bool, 'followers': int|None, 'total_views': int|None, 'videos': [{'id','title','views','likes','date','url'}], 'err': str|None}
YouTube: Data API v3 with YT_API_KEY (public counts). TikTok: public profile page JSON, no login.
Facebook: Graph API with FB_TOKEN page token (followers; views when available)."""
import json, urllib.error, urllib.request, urllib.parse, re, time, os, sys

UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36',
      'Accept-Language': 'ar,en;q=0.9'}
BASE = os.path.dirname(os.path.abspath(__file__)); DATA = os.path.join(BASE, 'data'); os.makedirs(DATA, exist_ok=True)
CFG = json.load(open(os.path.join(BASE, 'config.json')))
YT_KEY = os.environ.get('YT_API_KEY', '').strip()
FB_TOKEN = os.environ.get('FB_TOKEN', '').strip()

def get(u):
    return urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=60).read().decode('utf-8', 'replace')

def getj(u):
    try:
        return json.loads(get(u))
    except urllib.error.HTTPError as e:
        try: return json.loads(e.read().decode('utf-8', 'replace'))
        except Exception: raise e

def empty(err):
    return {'ok': False, 'followers': None, 'total_views': None, 'videos': [], 'err': err}

# --- YouTube: Data API v3, public statistics ---
def pull_youtube(c):
    if not YT_KEY: return empty('no YT_API_KEY')
    cid = c['channel_id']; q = urllib.parse.urlencode
    ch = getj('https://www.googleapis.com/youtube/v3/channels?' + q({'part': 'statistics,contentDetails', 'id': cid, 'key': YT_KEY}))
    items = ch.get('items') or []
    if not items: return empty('channel not found')
    st = items[0]['statistics']
    subs = int(st.get('subscriberCount', 0)); total = int(st.get('viewCount', 0))
    upl = items[0]['contentDetails']['relatedPlaylists']['uploads']
    pl = getj('https://www.googleapis.com/youtube/v3/playlistItems?' + q({'part': 'snippet', 'playlistId': upl, 'maxResults': CFG['max_videos_per_platform'], 'key': YT_KEY}))
    vids = {}
    for it in pl.get('items', []):
        sn = it['snippet']; vid = sn['resourceId']['videoId']
        vids[vid] = {'id': vid, 'title': sn['title'], 'date': sn['publishedAt'][:10],
                     'url': 'https://www.youtube.com/watch?v=' + vid, 'views': None, 'likes': None, 'comments': None}
    if vids:
        st2 = getj('https://www.googleapis.com/youtube/v3/videos?' + q({'part': 'statistics', 'id': ','.join(vids), 'key': YT_KEY}))
        for it in st2.get('items', []):
            s = it['statistics']; v = vids.get(it['id'])
            if v is not None:
                v['views'] = int(s.get('viewCount', 0)); v['likes'] = int(s.get('likeCount', 0)) if 'likeCount' in s else None; v['comments'] = int(s.get('commentCount', 0)) if 'commentCount' in s else None
    return {'ok': True, 'followers': subs, 'total_views': total, 'videos': list(vids.values()), 'err': None}

# --- TikTok: public profile page, no login ---
def pull_tiktok(c):
    html = get(c['url'])
    m = re.search(r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        m = re.search(r'<script id="SIGI_STATE"[^>]*>(.*?)</script>', html, re.S)
    if not m: return empty('profile JSON not found (blocked?)')
    d = json.loads(m.group(1))
    udd = d.get('__DEFAULT_SCOPE__', {}).get('webapp.user-detail', {})
    ui = (udd.get('userInfo') or {})
    stats = ui.get('statsV2') or ui.get('stats') or {}
    if not stats:
        return empty('no stats in profile JSON')
    fol = int(stats.get('followerCount', 0))
    vids = []
    im = d.get('ItemModule') or {}
    for vid, it in im.items():
        st = it.get('stats') or {}
        vids.append({'id': vid, 'title': (it.get('desc') or '')[:120],
                     'views': int(st.get('playCount', 0)), 'likes': int(st.get('diggCount', 0)), 'comments': int(st.get('commentCount', 0)),
                     'date': time.strftime('%Y-%m-%d', time.gmtime(int(it.get('createTime', 0)))),
                     'url': c['url'] + '/video/' + vid})
    vids.sort(key=lambda v: -(v['views'] or 0))
    extra = {}
    if stats.get('heartCount') is not None: extra['likes_total'] = int(stats['heartCount'])
    if stats.get('videoCount') is not None: extra['video_count'] = int(stats['videoCount'])
    return {'ok': True, 'followers': fol, 'total_views': None, 'videos': vids[:CFG['max_videos_per_platform']], 'err': None, **extra}

# --- Facebook: Graph API, page token (followers; views best-effort) ---
def pull_facebook(c):
    if not FB_TOKEN: return empty('no FB_TOKEN')
    pid = os.environ.get('FB_PAGE_ID', '').strip() or c['page_id']; q = urllib.parse.urlencode
    G = 'https://graph.facebook.com/v21.0/'
    pg = getj(G + pid + '?' + q({'fields': 'followers_count,fan_count,name', 'access_token': FB_TOKEN}))
    if 'error' in pg: return empty('graph: ' + pg['error'].get('message', 'err')[:120])
    fol = pg.get('followers_count') if pg.get('followers_count') is not None else pg.get('fan_count')
    fields = 'id,title,description,created_time,permalink_url,views,likes.summary(true).limit(0),comments.summary(true).limit(0)'
    seen = {}; dbg = []
    for edge in ('video_reels', 'videos'):
        try:
            r = getj(G + pid + '/' + edge + '?' + q({'fields': fields, 'limit': 25, 'access_token': FB_TOKEN}))
            if 'error' in r:
                dbg.append(edge + ': ' + r['error'].get('message', '')[:160]); continue
            for v in r.get('data', []):
                if v['id'] in seen: continue
                url = v.get('permalink_url') or ''
                if url.startswith('/'): url = 'https://www.facebook.com' + url
                seen[v['id']] = {'id': v['id'], 'title': (v.get('title') or v.get('description') or 'ريل')[:120],
                    'views': v.get('views'), 'likes': (v.get('likes') or {}).get('summary', {}).get('total_count'),
                    'comments': (v.get('comments') or {}).get('summary', {}).get('total_count'),
                    'date': (v.get('created_time') or '')[:10], 'url': url}
        except Exception as ex:
            print('fb', edge, 'fail', ex, file=sys.stderr)
    vids = sorted(seen.values(), key=lambda v: v['date'], reverse=True)[:CFG['max_videos_per_platform']]
    tv = sum(v['views'] or 0 for v in vids) if vids else None
    return {'ok': True, 'followers': fol, 'total_views': tv, 'videos': vids, 'err': None, 'source': 'api', 'debug': dbg + ['n=' + str(len(seen)), 'pid=' + pid[-4:]]}

def manual(key, res):
    # Optional structured drops committed as manual_<key>.json: {followers,total_views,likes_total,video_count,videos:[{id,title,views,likes,comments,shares,date,url}]}
    p = os.path.join(BASE, 'manual_%s.json' % key)
    if not os.path.exists(p): return res
    try: m = json.load(open(p))
    except Exception as ex:
        print('manual', key, 'bad', ex, file=sys.stderr); return res
    out = dict(res); out.update({k: v for k, v in m.items() if v is not None}); out['api_err'] = res.get('err'); out['ok'] = True; out['err'] = None
    return out

def main():
    out = {'updated': int(time.time()), 'brand': CFG['brand'], 'platforms': {}}
    for key, fn in (('youtube', pull_youtube), ('tiktok', pull_tiktok), ('facebook', pull_facebook)):
        try:
            out['platforms'][key] = fn(CFG.get(key, {}))
        except Exception as ex:
            out['platforms'][key] = empty(str(ex)[:200])
            print(key, 'fail', ex, file=sys.stderr)
        if key != 'youtube' and not (key == 'facebook' and out['platforms'][key].get('source') == 'api' and out['platforms'][key].get('videos')): out['platforms'][key] = manual(key, out['platforms'][key])
    json.dump(out, open(os.path.join(DATA, 'data.json'), 'w'), ensure_ascii=False)
    print('ok', {k: (v['ok'], v['err']) for k, v in out['platforms'].items()})

if __name__ == '__main__':
    main()
