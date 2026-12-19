"""Compare a game's plain PrizePicks lines with sportsbook odds (scoresandodds.com).

    python tools/scan_game.py <game id> [<game id> ...]

Game ids come from /games/list; NBA, NHL, NFL and college football (CFB) games can be mixed. Prints the plain (not odds-adjusted) lines ranked by the
books' no-vig chance; whole-number lines are scored with pushes removed.
"""
import os, sys, re, json, math, datetime, subprocess
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from prizepicks import api, schemas
from schema_fields import load_query
DL = os.environ.get('SCAN_DIR', 'output/scan')
os.makedirs(DL, exist_ok=True)
TEAMS = sys.argv[1:]  # team abbreviations, one per game
SLUG = {'NBA': {'ATL':'hawks','BOS':'celtics','BKN':'nets','CHA':'hornets','CHI':'bulls','CLE':'cavaliers','DAL':'mavericks',
                'DEN':'nuggets','DET':'pistons','GSW':'warriors','GS':'warriors','HOU':'rockets','IND':'pacers','LAC':'clippers',
                'LAL':'lakers','MEM':'grizzlies','MIA':'heat','MIL':'bucks','MIN':'timberwolves','NOP':'pelicans','NO':'pelicans',
                'NYK':'knicks','NY':'knicks','OKC':'thunder','ORL':'magic','PHI':'76ers','PHX':'suns','POR':'trail-blazers',
                'SAC':'kings','SAS':'spurs','SA':'spurs','TOR':'raptors','UTA':'jazz','UTAH':'jazz','WAS':'wizards','WSH':'wizards'},
        'NHL': {'ANA':'ducks','BOS':'bruins','BUF':'sabres','CGY':'flames','CAR':'hurricanes','CHI':'blackhawks','COL':'avalanche',
                'CBJ':'blue-jackets','DAL':'stars','DET':'red-wings','EDM':'oilers','FLA':'panthers','LA':'kings','LAK':'kings',
                'MIN':'wild','MTL':'canadiens','NSH':'predators','NJ':'devils','NJD':'devils','NYI':'islanders','NYR':'rangers',
                'OTT':'senators','PHI':'flyers','PIT':'penguins','SJ':'sharks','SJS':'sharks','SEA':'kraken','STL':'blues',
                'TB':'lightning','TBL':'lightning','TOR':'maple-leafs','UTA':'mammoth','VAN':'canucks','VGK':'golden-knights',
                'WSH':'capitals','WPG':'jets'}}
STATS = {'NBA': {'points':'Points','rebounds':'Rebounds','assists':'Assists','3 pointers':'3-PT Made',
                 'points & assists':'Pts+Asts','points & rebounds':'Pts+Rebs','points, rebounds, & assists':'Pts+Rebs+Asts',
                 'rebounds & assists':'Rebs+Asts','steals':'Steals','blocks':'Blocked Shots'},
         'NHL': {'shots on goal':'Shots On Goal','points':'Points','assists':'Assists','goals':'Goals',
                 'blocked shots':'Blocked Shots'}}
STATS['NFL'] = STATS['CFB'] = {'passing yards':'Pass Yards','rushing yards':'Rush Yards','receiving yards':'Receiving Yards',
                 'receptions':'Receptions','pass attempts':'Pass Attempts','completions':'Pass Completions',
                 'rush attempts':'Rush Attempts','rushing & receiving yards':'Rush+Rec Yds',
                 'passing & rushing yards':'Pass+Rush Yds','longest reception':'Longest Reception',
                 'longest rush':'Longest Rush','longest completion':'Longest Completion','kicking points':'Kicking Points'}
PATH = {'NBA':'nba', 'NHL':'nhl', 'NFL':'nfl', 'CFB':'ncaaf'}
# Football yardage spreads, as a share of the mean (a rough fit; used only when the books' line differs from PrizePicks').
SDF = {'Pass Yards':0.27, 'Pass+Rush Yds':0.27, 'Rush Yards':0.5, 'Receiving Yards':0.6, 'Rush+Rec Yds':0.5,
       'Longest Reception':0.5, 'Longest Rush':0.6, 'Longest Completion':0.35}
def slug(lg, team):
    if team['abbreviation'] in SLUG.get(lg, {}): return SLUG[lg][team['abbreviation']]
    base = team.get('market') if lg == 'CFB' else team.get('name')
    return re.sub(r'[^a-z0-9]+', '-', (base or '').lower()).strip('-')
COUNT = {'Rebounds','Assists','3-PT Made','Steals','Blocked Shots','Rebs+Asts','Shots On Goal','Goals',
         'Receptions','Pass Attempts','Pass Completions','Rush Attempts','Kicking Points'}
def q(schema, **p):
    d, e = load_query(schema, {k: str(v) for k, v in p.items()})
    if e: raise SystemExit(e)
    return d
def board(gid, league, odds_type='standard'):
    out, page = [], 1
    while True:
        r = api.projections_list(**q(schemas.ProjectionsListSchema, league=league, game=gid, odds_type=odds_type, page=page))
        out += r['projections']
        if page >= ((r.get('pagination') or {}).get('total_pages') or 1): return out
        page += 1
def imp(o):
    o = o.strip().lower()
    if o in ('even', 'ev'): o = '+100'
    v = int(o)
    return 100/(v+100) if v > 0 else -v/(-v+100)
def norm_cdf(x): return 0.5*(1+math.erf(x/math.sqrt(2)))
def p_over(stat, m, line, league='NBA'):  # P(X > line)
    if stat in COUNT or league == 'NHL':
        k = math.floor(line); r = m/0.3; pr = r/(r+m)
        pk = pr**r; s = pk
        for i in range(1, k+1):
            pk *= (i-1+r)/i*(1-pr); s += pk
        return 1-s
    sd = max(SDF[stat]*m, 5) if stat in SDF else 1.35*math.sqrt(max(m, 1))
    return 1-norm_cdf((math.floor(line)+0.5-m)/sd)
def fit(stat, line, p, league='NBA'):
    lo, hi = 0.01, 600
    for _ in range(60):
        mid = (lo+hi)/2
        if p_over(stat, mid, line, league) < p: lo = mid
        else: hi = mid
    return (lo+hi)/2
now = datetime.datetime.now(datetime.UTC)
print('now', now.strftime('%H:%M UTC'))
results, demons = [], []
for t in TEAMS:
    gid = t
    g = api.games_details(**q(schemas.GameSchema, game=gid))
    lg = g['league']; STAT = STATS[lg]
    home, away = g['home_team']['abbreviation'], g['away_team']['abbreviation']
    label = f'{away} @ {home}'
    print('\nGAME', label, gid, g['status'], g['start_time'])
    fn = f'{DL}/sao_{lg}_{home}.html'
    url = f"https://www.scoresandodds.com/{PATH[lg]}/{slug(lg, g['home_team'])}-vs-{slug(lg, g['away_team'])}"
    code = subprocess.run(['curl','-sL','-m','40','-A','Mozilla/5.0','-o',fn,'-w','%{http_code}',url],capture_output=True,text=True).stdout
    print('odds page', url, code)
    h = open(fn, encoding='utf-8', errors='replace').read()
    m0 = re.search(r'data-key="odds-table--[a-z-]+-p-', h); first = m0.start() if m0 else len(h)
    ncol = len(re.findall(r'<td class="game-odds">', h[first:h.find('</tr>', h.find('data-stat=', first))]))
    hdr = re.findall(r'icn-([a-z0-9]+)\.png" alt', h[:first])[-(ncol or 11):]
    quotes = {}  # (name, stat) -> list of (book, line, fair_over)
    rows = re.findall(r'<tr class="[^"]*" data-delta="[^"]*" data-name="([^"]+)" data-stat="([^"]+)">(.*?)</tr>', h, re.S)
    byk = {}
    for n, s, row in rows:
        cells = re.findall(r'<td class="game-odds">(.*?)</td>', row, re.S)
        vals = []
        for b, c in zip(hdr, cells):
            v = re.findall(r'class="data-value">\s*([ou])([\d.]+)\s*<', c); o = re.findall(r'class="data-odds">\s*([^<]+?)\s*<', c)
            vals.append((b, v[0] if v else None, o[0] if o else None))
        byk.setdefault((n, s), []).append(vals)
    for (n, s), lst in byk.items():
        if s not in STAT or len(lst) < 2: continue
        ov, un = lst[0], lst[1]
        for (b, v1, o1), (_, v2, o2) in zip(ov, un):
            if b in ('prizepicks','underdog','sleeper') or not v1 or not v2 or not o1 or not o2: continue
            if v1[0] != 'o' or v2[0] != 'u' or v1[1] != v2[1]: continue
            try: io, iu = imp(o1), imp(o2)
            except ValueError: continue
            quotes.setdefault((n, STAT[s]), []).append((b, float(v1[1]), io/(io+iu)))
    for p in board(gid, lg):
        if p['player'].get('is_combo'): continue
        name = p['player']['name']; st = p['stat_type']; L = float(p['line_score'])
        qs = quotes.get((name.lower(), st))
        if not qs: continue
        exact = [x for x in qs if x[1] == L]
        if exact:
            po = sum(x[2] for x in exact)/len(exact); pu = 1-po; pp = 0; how = f'{len(exact)} books same line'
        else:
            ms = [fit(st, x[1], x[2], lg) for x in qs]; m = sum(ms)/len(ms)
            po = p_over(st, m, L, lg)
            if L == int(L):
                pu = 1-p_over(st, m, L-1, lg); pp = 1-po-pu
            else:
                pu = 1-po; pp = 0
            how = f'{len(qs)} books at ' + ','.join(sorted({f"{x[1]:g}" for x in qs}))
        cond_o = po/(po+pu); cond_u = pu/(po+pu)
        side, pr = ('More', cond_o) if cond_o >= cond_u else ('Less', cond_u)
        results.append(dict(league=lg, game=label, start=g['start_time'], player=name, team=p['player']['team']['abbreviation'], stat=st, line=L,
                            side=side, prob=pr, push=pp, adj=bool(p.get('has_adjusted_odds')), how=how))
    # Demons (red face) are More only. Books rarely post their number, so most are estimated from the main line.
    for p in board(gid, lg, 'demon'):
        if p['player'].get('is_combo'): continue
        name = p['player']['name']; st = p['stat_type']; L = float(p['line_score'])
        qs = quotes.get((name.lower(), st))
        if not qs: continue
        exact = [x for x in qs if x[1] == L]
        if len(exact) >= 3:  # one or two books alone at a demon number proved unreliable (Dec 18: 0 of 5)
            pr, pp, how = sum(x[2] for x in exact)/len(exact), 0, f'{len(exact)} books same line (' + ','.join(x[0] for x in exact) + ')'
        else:
            m = sum(fit(st, x[1], x[2], lg) for x in qs)/len(qs); po = p_over(st, m, L, lg)
            pp = p_over(st, m, L-1, lg) - po if L == int(L) else 0
            pr = po/(1-pp); how = f'estimated from {len(qs)} books at ' + ','.join(sorted({f"{x[1]:g}" for x in qs}))
        demons.append(dict(league=lg, game=label, start=g['start_time'], player=name, stat=st, line=L, side='More',
                           prob=pr, push=pp, how=how))
results.sort(key=lambda r: -r['prob'])
demons.sort(key=lambda r: -r['prob'])
json.dump({'standard': results, 'demon': demons}, open(f'{DL}/scan_'+'_'.join(TEAMS)+'.json','w'), indent=1)
print('\nPLAIN (not odds-adjusted), top by books %:')
for r in [r for r in results if not r['adj']][:25]:
    print(f"{r['prob']:.3f} {r['game']:10} {r['player']:22} {r['stat']:14} {r['side']:4} {r['line']:g}  push {r['push']:.2f} | {r['how']}")
print('\nODDS-ADJUSTED, top:')
for r in [r for r in results if r['adj']][:12]:
    print(f"{r['prob']:.3f} {r['game']:10} {r['player']:22} {r['stat']:14} {r['side']:4} {r['line']:g} | {r['how']}")
print('counts: plain', sum(not r['adj'] for r in results), 'adjusted', sum(r['adj'] for r in results))
print('\nDEMONS (red face, More only), top by estimated chance:')
for r in demons[:10]:
    print(f"{r['prob']:.3f} {r['game']:10} {r['player']:22} {r['stat']:14} More {r['line']:g}  push {r['push']:.2f} | {r['how']}")
