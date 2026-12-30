"""One offline Q2.1 replay in an externally verified, private Linux projection.

This is not a sandbox or an attestation of the history's provenance. See 07-012.
"""
import bisect
import csv
import hashlib
import importlib.util
import json
import math
import os
import re
import sqlite3
import sys
import zlib
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

APP = Path('/app')
INPUT = Path('/input')
Q = 'Q2.1_纯物理五核全天候'
STRAT = '有效策略/'
POOL = APP / STRAT / (Q + '.py')
TZ = timezone(timedelta(hours=8))
# PascalMore/btc@5004660c1b83462a09ba48dcf89104cf7d6ebec9, raw Git blob IDs.
ORIGINALS = {
    'backtest_cache.py': 'c111625c014aae3e43a7f00c3d734c69e6c19528',
    'backtest_history.py': '85a10d686d40249f7251afda8af1f8268bc33a6f',
    'btc_simulator_gui.py': '87a575f1fac357223b65a5e88ebccb2b5d0bbacb',
    'calendar_views.py': '1445675036b8dda70d581b3b1ba76d3cc3d231f7',
    'execution_model.py': '0090d6a6d906c446074167f9e60d3d19fcf557da',
    'realtime_core.py': '640fbac4f63caf76a18dc07e574b476e3fa58450',
    'safety.py': '84c344f08b7ae1d32a1394a320e76a5b536bc57d',
    'strategy_runtime.py': '60b23b38f70faa84276062d107515485c76d5c10',
    'strategy_selector.py': 'd0837c231e9df484bff59ebc89970c55cd1f87e5',
    'software_dashboard.py': 'b371bede3a57f66d616d37753116c7f476fc0004',
    'quant_ui.py': '1b8e532553e1a08f6bc966a5af4690c8aa7db905',
    STRAT + Q + '.py': '465adb7b771d0652d63435750f9a539382153a32',
    STRAT + '_pool_engine.py': '4cd47ac1fab52ec95ef793ea14f5e8d72fd2e401',
    STRAT + '_kelly_sizing.py': '7052031c7a3a775c5cfdab3ea386c162a7727938',
    STRAT + '_core_runtime.py': '5a3685ddabaf4379820975477b7b9887283adb84',
    STRAT + 'B4.0_B段_纯扩散双斜率.py': '976164ec1ec78e16dbf98652668f27be9b8a03a8',
    STRAT + 'B3.0_B段_方差压缩锚定.py': 'bb591eac9e8f6474da8ee8574cbc999cc6f2f33e',
    STRAT + 'B1.0_B段_反射高优锁胜.py': 'f1b7f14467a563823da3b8c3f888be88b60694da',
    STRAT + 'A4.0_A段_越线回归确认.py': '54e98fe536b804d97e1b40bd24c9e94f7bfd7ee3',
    STRAT + 'E1.0_稳态路径持有.py': 'e4613e9d1f735c6675739d5a38ad9ba2b5700b3e',
    STRAT + '_原策略库/B5.0_全天候双体制旗舰.py': '218edd977175bb4ad2d2cfabe51785fc2250f303',
    STRAT + '_原策略库/_kelly_sizing.py': '7052031c7a3a775c5cfdab3ea386c162a7727938',
}
COLUMNS = {
    'rounds': 'id,start,end,market_id,target,final,provider,yes_name,raw',
    'samples': 'ts,sample_ms,round_id,market_id,target_price,reference_price,reference_event_ms,'
               'reference_recv_ms,reference_topic,spot_price,spot_event_ms,spot_recv_ms,'
               'book_update_ms,book_recv_ms,book_connected,reference_connected,spot_connected',
    'frames': 'id,recv_ms,topic,market_id,payload',
    'stream_events': 'id,recv_ms,stream,connected',
    'fee_history': 'id,recv_ms,market_id,fee_bps',
}


class Refusal(ValueError):
    """Safe diagnostic; never forward engine or untrusted database text."""


def _check(ok, reason):
    if not ok:
        raise Refusal(reason)


def _parse(args):
    _check(len(args) == 11 and args[0] == 'backtest', 'expected backtest and five pairs')
    opts = dict(zip(args[1::2], args[2::2]))
    _check(opts.keys() == {'--strategy','--safety','--db','--day','--output'}, 'option set')
    _check(opts['--strategy'] == 'Q2.1' and opts['--safety'] == 'builtin', 'strategy/safety')
    _check(all(value and not value.startswith('-') for value in opts.values()), 'missing value')
    day = opts['--day']
    try:
        _check(date.fromisoformat(day).isoformat() == day, 'day format')
    except ValueError:
        raise Refusal('invalid calendar day') from None
    return opts['--db'], day, opts['--output']


def _paths(database, output):
    _check(sys.platform == 'linux' and sys.flags.isolated and sys.dont_write_bytecode
           and not sys.flags.optimize and Path(__file__) == APP/'btc5m_cli.py', 'interpreter')
    required = {'HOME','LOCALAPPDATA','TMPDIR','TZ','LANG'}
    _check(os.environ.get('PWD','/app')=='/app', 'working directory')
    _check(required <= os.environ.keys() <= required | {'OPENBLAS_NUM_THREADS','PATH','LC_ALL','PWD'},
           'environment keys')
    _check(os.environ['TZ'] in ('CST-8','Asia/Shanghai') and os.environ['LANG']=='C.UTF-8', 'locale')
    db, out = Path(database), Path(output)
    for value, path in ((database,db),(output,out)):
        _check(path.is_absolute() and str(path)==value and path.resolve()==path
               and value.isprintable() and '..' not in path.parts, 'absolute canonical paths')
    _check(db.parent==INPUT and db.is_file() and db.stat().st_nlink==1, 'input path')
    roots = [APP, INPUT, out.parent, *(Path(os.environ[k]) for k in ('HOME','LOCALAPPDATA','TMPDIR'))]
    for i, root in enumerate(roots):
        _check(root.is_absolute() and root.resolve(strict=True)==root and root.is_dir(), 'private path')
        _check(all(root!=other and root not in other.parents and other not in root.parents
                   and not root.samefile(other) for other in roots[:i]), 'overlapping paths')
        if i<2:
            _check(os.statvfs(root).f_flag & os.ST_RDONLY, 'read-only projection')
        else:
            _check(os.access(root, os.W_OK) and not any(root.iterdir()), 'nonempty/private root')
    return db, out


def _verify_tree(root):
    expected = set(ORIGINALS) | {'btc5m_cli.py','有效策略','有效策略/_原策略库'}
    _check(root.resolve()==root, 'app root')
    for path in root.rglob('*'):
        name = path.relative_to(root).as_posix()
        _check(name in expected and not path.is_symlink(), 'unexpected app entry')
        expected.remove(name)
        if name.endswith('.py'):
            _check(path.is_file() and path.stat().st_nlink==1 and not path.stat().st_mode & 0o111,
                   f'file mode {name}')
        else:
            _check(path.is_dir(), 'strategy directory')
        if name in ORIGINALS:
            data = path.read_bytes()
            oid = hashlib.sha1(f'blob {len(data)}\0'.encode()+data).hexdigest()
            _check(oid==ORIGINALS[name], f'blob {name}')
    _check(not expected, 'missing '+min(expected,default=''))


def _load():
    _verify_tree(APP)
    modules = {Path(k).stem: APP/k for k in ORIGINALS if '/' not in k}
    _check(not modules.keys() & sys.modules.keys() and str(APP) not in sys.path, 'preload')
    sys.path.insert(0,str(APP))
    for name,path in modules.items():
        spec = importlib.util.find_spec(name)
        _check(spec and spec.origin==str(path), f'import {name}')
    import tkinter
    import numpy
    import websocket
    _check((sys.version_info[:3],tkinter.TkVersion,numpy.__version__,websocket.__version__,
            sqlite3.sqlite_version)==((3,13,13),9.0,'2.5.0','1.9.2','3.50.4')
           and importlib.util.find_spec('orjson') is None, 'dependency versions')
    import btc_simulator_gui as gui
    for name,path in modules.items():
        if name in sys.modules:
            _check(sys.modules[name].__file__==str(path), f'loaded {name}')
    _check(gui.CONFIG==Path(os.environ['LOCALAPPDATA'])/'BTCReplay/settings.json', 'config path')
    return gui


def _identity(path):
    _check(list(path.parent.iterdir())==[path] and path.is_file() and not path.is_symlink(),
           'single snapshot / sidecar')
    stat = path.stat()
    with path.open('rb') as handle:
        digest = hashlib.file_digest(handle,'sha256').hexdigest()
    return stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,digest


def _number(value):
    return type(value) in (float,int) and math.isfinite(value)


def _stamp(value):
    return _number(value) and value>0 and int(value)==value


def _visible(row, stream):
    price = row[stream+'_price']
    event,recv,sample = row[stream+'_event_ms'],row[stream+'_recv_ms'],row['sample_ms']
    return (_number(price) and price>0 and all(map(_stamp,(event,recv,sample)))
            and event<=recv<=sample)


def _prefix(stream, times, point):
    left = point - (300000 if stream=='reference' else 120000)
    index = bisect.bisect_right(times,left)-1
    _check(index>=0, f'{stream} left missing {left}')
    previous = times[index]
    _check(left-previous<=8000, f'{stream} left {previous} {left}')
    for current in times[index+1:]:
        _check(current-previous<=8000, f'{stream} gap {previous} {current}')
        previous = current
    _check(point-previous<=8000, f'{stream} tail {previous} {point}')


def _warmup(con, point):
    # X.REFERENCE_QUARANTINES_MS is empty at the pinned revision. No imputation.
    for stream in ('reference','spot'):
        events = []
        for row in con.execute(f'SELECT sample_ms,{stream}_price,{stream}_event_ms,{stream}_recv_ms '
                               'FROM samples WHERE sample_ms<=? ORDER BY sample_ms,ts',(point,)):
            if _visible(row,stream):
                event = row[stream+'_event_ms']
                if not events or event>events[-1]:
                    events.append(event)
        _prefix(stream,events,point)


def _epoch(value):
    if _number(value):
        return value/1000 if value>1e11 else value
    return datetime.fromisoformat(value.replace('Z','+00:00')).timestamp()


def _direction(name):
    name = name.lower()
    if name in ('up','涨','上涨'):
        return 'up'
    if name in ('down','跌','下跌'):
        return 'down'
    raise Refusal('unknown direction')


def _identifier(value,field):
    if isinstance(value,str):
        _check(value.strip().isdecimal(),field)
        value = int(value)
    _check(_stamp(value),field)
    return int(value)


def _market(row):
    raw = json.loads(row['raw'])
    rid = row['id']
    _check(isinstance(rid,str) and rid and not rid.startswith('unresolved-')
           and rid==str(raw.get('slug') or raw.get('id')), 'round id')
    _check(_epoch(raw['startsAt'])==row['start'] and _epoch(raw['endsAt'])==row['end']
           and row['end']==row['start']+300, 'round boundary')
    market, = [m for m in raw['markets'] if _identifier(m['id'],'market id')==row['market_id']]
    variant = {}
    for obj in (market,raw):
        variant.update(obj.get('variantData') or {})
        details = obj.get('variantDetails') or {}
        for name in ('crypto','upDown'):
            variant.update(details.get(name) or {})
    label = ' '.join(str(obj.get(key,'')) for obj in (raw,market,variant)
                     for key in ('slug','title','symbol','asset','ticker','name'))
    _check(re.search(r'\b(?:btc|bitcoin)\b',label,re.I), 'BTC market')
    _check(row['provider'].upper()==variant['priceFeedProvider'].upper()=='CHAINLINK','provider')
    for field,key in [('target','startPrice'),('final','endPrice')]:
        _check(_number(row[field]) and row[field]>0 and row[field]==float(variant[key]),field)
    yes, = [item for item in market['outcomes'] if _identifier(item['indexSet'],'indexSet')==1]
    direction = _direction(row['yes_name'])
    _check(len(market['outcomes'])==2 and _direction(yes['name'].strip())==direction,
           'direction conflict')
    speed = market.get('speedBump')
    if speed is None:
        speed = {}
    _check(isinstance(speed,dict),'speedBump')
    for field,value in [('decimalPrecision',market.get('decimalPrecision',4)),
                        ('delayMs',speed.get('delayMs')),('liveDelayMs',speed.get('liveDelayMs'))]:
        if value is None and field!='decimalPrecision':
            continue
        if isinstance(value,str):
            _check(value.strip().isdecimal(),field)
            value = int(value)
        _check(value is not None and _number(value) and int(value)==value and value>=0,field)
    if speed.get('liveFrom') is not None and speed.get('liveDelayMs') is not None:
        try:
            datetime.fromisoformat(str(speed['liveFrom']).replace('Z','+00:00')).timestamp()
        except (ValueError,OverflowError,OSError):
            raise Refusal('liveFrom') from None
    for item in market['outcomes']:
        if item is not yes:
            _check(_identifier(item['indexSet'],'indexSet')==2 and _direction(item['name'].strip())!=direction,
                   'opposite outcome')


def _liquidity(con, row, sessions, session_times):
    mid = row['market_id']
    start, end = row['start']*1000, row['end']*1000
    fee_seen = False
    for stamp,fee in con.execute('SELECT recv_ms,fee_bps FROM fee_history WHERE market_id=? '
                                 'AND recv_ms<? ORDER BY recv_ms,id',(mid,end)):
        _check(_stamp(stamp) and _number(fee) and 0<=fee<=10000, 'fee_history value')
        fee_seen = True
    _check(fee_seen,'fee_history missing')
    connected = False
    for kind in ('predictOrderbook','predictTradingStatus','predictMarketStatus'):
        topic = f'{kind}/{mid}'
        sql = 'SELECT recv_ms,payload FROM frames WHERE market_id=? AND topic=? AND recv_ms'
        prior = con.execute(sql+'<? ORDER BY recv_ms DESC,id DESC LIMIT 1',(mid,topic,start)).fetchone()
        current = con.execute(sql+'>=? AND recv_ms<? ORDER BY recv_ms,id',(mid,topic,start,end))
        from itertools import chain
        for stamp,blob in chain([prior] if prior else [],current):
            message = json.loads(zlib.decompress(blob))
            data = message['data']
            _check(_stamp(stamp) and message.get('topic',topic)==topic, 'frames topic/time')
            if kind!='predictOrderbook':
                _check(isinstance(data,(dict,str)), 'status')
                continue
            _check(_identifier(data.get('marketId',mid),'book market')==mid, 'book market')
            update = data.get('updateTimestampMs',data.get('timestamp'))
            if update is not None:
                _check(_epoch(update)>0 and math.isfinite(_epoch(update)), 'book update')
            for side in ('asks','bids'):
                levels = data[side]
                _check(isinstance(levels,list), 'book '+side)
                for level in levels:
                    _check(isinstance(level,list) and len(level)>=2,'book level')
                    price,size = level[:2]
                    _check(not isinstance(price,bool) and not isinstance(size,bool)
                           and 0<float(price)<1 and 0<float(size)<math.inf, 'book price/size')
            if not data['asks'] or not data['bids']:
                continue
            index = bisect.bisect_right(session_times,max(stamp,start))-1
            if index>=0 and sessions[index][1] and session_times[index]<stamp:
                connected = True
    _check(connected,'frames/prediction session')


def _available(history,row):
    # Use G's own selectors, not a second session/status model. Sample coverage
    # and possible Q ticks are witnesses, not an all-seconds strict requirement.
    history.load_round(dict(row))
    fee = book = False
    for sample in history.by_round.get(row['id'],[]):
        ms = int(sample[1])
        phase = ms//1000*1000+500
        points = [ms]
        if ms<=phase and 110000<=phase-row['start']*1000<=265000:
            points.append(phase)
        for point in points:
            _check(row['start']*1000<=point<row['end']*1000,f'samples association ms={point}')
            fee = fee or history.fee(row['market_id'],point) is not None
            if not book:
                depth,_ = history.book(point)
                book = bool(depth and depth.get('asks') and depth.get('bids'))
            if fee and book:
                return
    _check(fee,'fee_history unavailable')
    _check(book,'frames/prediction session unavailable')


def _inspect(con, day):
    _check(con.execute('PRAGMA integrity_check').fetchone()[0]=='ok','integrity')
    tables = {r[1] for r in con.execute('PRAGMA table_list') if r[0]=='main' and r[2]=='table'}
    for name,columns in COLUMNS.items():
        _check(name in tables,'table '+name)
        fields = {r[1] for r in con.execute(f'PRAGMA table_info({name})')}
        _check(set(columns.split(','))<=fields,'columns '+name)
        con.execute(f'SELECT {columns} FROM {name} LIMIT 1').fetchone()
    start = int(datetime.fromisoformat(day).replace(tzinfo=TZ).timestamp())
    end = start+86400
    rows = list(con.execute('SELECT * FROM rounds WHERE start>=? AND start<? ORDER BY start',
                            (start,end)))
    rounds = {}
    markets = set()
    for i,expected in enumerate(range(start,end,300)):
        _check(i<len(rows) and rows[i]['start']==expected, f'round missing/conflict {expected}')
        row = rows[i]
        try:
            _market(row)
        except Exception as exc:
            reason = str(exc) if isinstance(exc,Refusal) else 'raw'
            raise Refusal(f'round {expected} {reason}') from exc
        _check(row['id'] not in rounds and _stamp(row['market_id']) and row['market_id'] not in markets,
               f'round duplicate {expected}')
        rounds[row['id']] = expected
        markets.add(row['market_id'])
    _check(len(rows)==288, 'round count')
    _warmup(con,start*1000+110500)
    sessions = list(con.execute("SELECT recv_ms,connected FROM stream_events WHERE stream='prediction' "
                                'ORDER BY recv_ms,id'))
    _check(all(_stamp(t) and flag in (0,1) for t,flag in sessions),'stream_events')
    times = [r[0] for r in sessions]
    seen = {key:set() for key in rounds}
    previous = None
    # History groups the entire snapshot by round id, not just the selected day.
    sql = ('SELECT * FROM samples WHERE (ts>=? AND ts<?) OR round_id IN '
           '(SELECT id FROM rounds WHERE start>=? AND start<?) ORDER BY ts')
    for sample in con.execute(sql,(start,end,start,end)):
        ts = sample['ts']
        _check(_stamp(ts) and start<=ts<end,f'samples association {ts}')
        row = rows[int((ts-start)//300)]
        rid = row['id']
        _check(_stamp(ts) and ts!=previous and sample['round_id']==rid
               and sample['market_id']==row['market_id'] and _stamp(sample['sample_ms'])
               and row['start']*1000<=sample['sample_ms']<row['end']*1000,
               f'samples association {ts}')
        previous = ts
        _check(all(sample[k] in (0,1) for k in ('reference_connected','spot_connected','book_connected')),
               f'connection flags {ts}')
        if sample['book_connected'] and _stamp(sample['book_recv_ms']) and (
                sample['book_recv_ms']<=sample['sample_ms'] and _stamp(sample['book_update_ms'])):
            seen[rid].add('book')
        if sample['target_price'] is not None:
            _check(sample['target_price']==row['target'],f'target {ts}')
            seen[rid].add('target')
        for stream in ('reference','spot'):
            if _visible(sample,stream) and sample[stream+'_connected']==1:
                if stream=='reference':
                    _check(sample['reference_topic']=='chainlinkAssetPriceUpdate/1',f'topic {ts}')
                seen[rid].add(stream)
    gui = sys.modules['btc_simulator_gui']  # verified by _load before INPUT
    history = gui.History(con,dict(gui.DEFAULTS,fee_bps_override=None,_disable_round_cache=True))
    for row in rows:
        missing = {'reference','spot','target','book'}-seen[row['id']]
        _check(not missing, f"round {row['start']} missing {','.join(sorted(missing))}")
        try:
            _liquidity(con,row,sessions,times)
            _available(history,row)
        except Exception as exc:
            reason = str(exc) if isinstance(exc,Refusal) else 'frames payload'
            raise Refusal(f"round {row['start']} {reason}") from exc
    return rounds


def _input(db, day):
    _check('TEST_FIXTURE' not in db.name.upper(), 'fixture name')
    _check(db.name.lower() not in ('real_trading.sqlite','live_watch.sqlite'), 'non-market database')
    identity = _identity(db)
    _check(identity[-1]!='bd43e26602f29bb4fa623510b4a307488bcb2b7cd1f5c727b1f9a16eda453003',
           'fixture digest')
    with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True,timeout=20)) as con:
        con.row_factory = sqlite3.Row
        con.execute('BEGIN')
        keys = _inspect(con,day)
    return identity,keys


def _reserve(out):
    out.mkdir(mode=0o700)


def _configure(gui, db, day, out):
    folder = str(POOL.parent)
    initial = dict(gui.DEFAULTS,database=str(db),day=day,output=str(out),strategy_folder=folder,
                   profiles=[],beijing_hours=[],coverage_mode='window',parallel_backtest=False,
                   _disable_round_cache=True,_isolated_report_root=str(out))
    with gui.CONFIG.open('x',encoding='utf-8') as handle:
        json.dump(initial,handle,ensure_ascii=False)
    config = gui.load_config()
    _check(config==initial and not any(config[k] for k in ('safety_folder','safety_policy_file',
           'safety_policy_path','last_data_dir','last_strategy_dir','last_safety_dir')), 'settings')
    gui.load_safety(folder,config)
    safety = gui.BUILTIN_SAFETY
    fingerprint = json.dumps(dict(settings=safety.PAPER_SETTINGS,limits=safety.PAPER_LIMITS,
                                  slippage_bps=200),ensure_ascii=False,sort_keys=True,separators=(',',':'))
    _check(gui.SAFETY_MODULE is safety and config['_safety_limits']==safety.PAPER_LIMITS
           and config['_safety_sha256']==hashlib.sha256(fingerprint.encode()).hexdigest()
           and all(config[k]==v for k,v in safety.PAPER_SETTINGS.items()), 'builtin safety')
    config['profiles'] = gui.load_strategy_folder(folder,config,source_files=[str(POOL)])
    _check(len(config['profiles'])==1,'profile count')
    profile = config['profiles'][0]
    _check(profile['name']==Q and profile['_source_file']==str(POOL)
           and profile['_source_sha256']==hashlib.sha256(POOL.read_text('utf-8-sig').encode()).hexdigest()
           and not gui.STRATEGY_SIZERS, 'pool registration')
    for registry in (gui.STRATEGY_SIGNALS,gui.STRATEGY_EXITS):
        _check(list(registry)==[Q] and callable(registry[Q])
               and registry[Q].__code__.co_filename==str(POOL.parent/'_pool_engine.py'),'pool callback')
    return config


def _run(gui, config):
    return gui.run_backtest(config,progress=lambda message: None)


def _csv(folder, name):
    with (folder/name).open(encoding='utf-8-sig',newline='') as handle:
        reader = csv.DictReader(handle,strict=True)
        rows = list(reader)
        _check(rows and reader.fieldnames and len(set(reader.fieldnames))==len(reader.fieldnames)
               and all(None not in row and None not in row.values() for row in rows),name)
        return rows


def _evidence(out, folder, summaries, config, keys):
    _check(folder.parent==out and re.fullmatch(r'[0-9]{8}_[0-9]{6}_[0-9]{6}',folder.name)
           and list(out.iterdir())==[folder] and folder.is_dir() and folder.resolve()==folder,'report root')
    trace = 'traces/'+Q.replace('.','')+'.json'
    expected = {'parameters.json','round_coverage.csv','trades.csv','summary.csv','traces',trace}
    for path in folder.rglob('*'):
        name = path.relative_to(folder).as_posix()
        _check(name in expected and not path.is_symlink() and (path.is_dir() if name=='traces'
               else path.is_file() and path.stat().st_nlink==1), 'report entry')
        expected.remove(name)
    _check(not expected,'missing '+min(expected,default=''))
    _check(json.loads((folder/'parameters.json').read_text())==config,'parameters')
    coverage = _csv(folder,'round_coverage.csv')
    trades = _csv(folder,'trades.csv')
    for records in (coverage,trades):
        _check([r['round_id'] for r in records]==list(keys),'round keys')
        for row in records:
            stamp = keys[row['round_id']]
            _check(row['start']==datetime.fromtimestamp(stamp,TZ).strftime('%Y-%m-%d %H:%M:%S'),
                   f'round start {stamp}')
    for row in coverage:
        filled = int(row['imputed_seconds'])
        _check(row['complete']==row['window_complete']=='True' and row['missing_seconds']=='0'
               and 0<=filled<=2 and int(row['recorded_seconds'])+filled==300
               and row['strict_complete'] in ('True','False') and row['reason'], 'window '+row['start'])
    bundle = json.loads((folder/trace).read_text())
    closed = set()
    for row in trades:
        _check(row['strategy']==Q and row['status'] in ('closed','no_entry'),'status '+row['start'])
        if row['status']=='closed':
            key = str(keys[row['round_id']])
            closed.add(key)
            _check(not row['reason'].startswith('safety:shadow') and row['side'] in ('up','down')
                   and row['entry_time'] and row['exit_time'] and float(row['cost'])>0
                   and all(math.isfinite(float(row[k])) for k in ('cost','returned','pnl','fees_usdt'))
                   and not row['data_gap_reason'] and not row['data_gap_time'], 'trade '+key)
            buy = bundle[key][0]
            _check(buy['event']=='buy' and buy['side']==row['side'] and buy['amount']==float(row['cost'])
                   and 0<buy['net_shares']<math.inf, 'trace '+key)
    _check(closed and set(bundle)==closed, 'closed traces')
    summary, = summaries
    _check(_csv(folder,'summary.csv')==[{k:'' if v is None else str(v) for k,v in summary.items()}],
           'summary file')
    _check(summary['strategy']==Q and summary['coverage_mode']=='window' and summary['uncertain_rounds']==0
           and summary['eligible_complete_rounds']==summary['window_complete_rounds']==len(keys)
           and summary['strict_complete_rounds']==sum(r['strict_complete']=='True' for r in coverage)
           and summary['closed_rounds']==len(closed) and summary['no_entry_rounds']==len(keys)-len(closed)
           and summary['complete_profit_available'] is True, 'summary counts')


def main(args: list[str]) -> int:
    """Run one pre-authorized local replay; return only the first failed stage."""
    stage, day = 'ARGUMENT','unknown'
    try:
        database,day,output = _parse(args)
        stage = 'ENVIRONMENT'
        db,out = _paths(database,output)
        with redirect_stdout(None), redirect_stderr(None):
            gui = _load()
            stage = 'INPUT'
            identity,keys = _input(db,day)
            stage = 'OUTPUT'
            _reserve(out)
            stage = 'ENGINE'
            config = _configure(gui,db,day,out)
            expected = json.loads(json.dumps(dict(config,data_quality_revision=gui.DATA_QUALITY_REVISION)))
            result = _run(gui,config)
            stage = 'EVIDENCE'
            summaries,folder = result
            _check(_identity(db)==identity,'snapshot changed')
            _verify_tree(APP)
            _evidence(out,folder,summaries,expected,keys)
    except Exception as exc:
        reason = str(exc) if isinstance(exc,Refusal) else type(exc).__name__
        if isinstance(exc, OSError):
            reason += f' errno={exc.errno}'
        elif isinstance(exc, sqlite3.Error):
            reason += ' '+getattr(exc,'sqlite_errorname','unknown')
        elif not isinstance(exc,Refusal):
            last = exc.__traceback__
            while last and last.tb_next:
                last = last.tb_next
            if last:
                reason += f' {Path(last.tb_frame.f_code.co_filename).name}:{last.tb_lineno}'
        print(f'{stage} {" ".join(reason.splitlines())} day={day}',file=sys.stderr)
        return 2 if stage=='ARGUMENT' else 1
    print('REPLAYED',day,Q,identity[-1],folder)
    return 0


if __name__=='__main__':
    raise SystemExit(main(sys.argv[1:]))
