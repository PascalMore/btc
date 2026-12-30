"""TEST_FIXTURE only. No target imports on the host. Formal comparisons need external evidence."""
import csv
import hashlib
import json
import math
import os
import runpy
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zlib
from contextlib import closing
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = Path('/app')
CLI = 'btc5m_cli.py'
GUI = 'btc_simulator_gui.py'
Q = 'Q2.1_纯物理五核全天候'
STRAT = '有效策略/'
DAY = '2026-12-01'
TZ = timezone(timedelta(hours=8))
D = int(datetime.fromisoformat(DAY).replace(tzinfo=TZ).timestamp())
DB = '/input/TEST_FIXTURE.sqlite'
OUT = '/reports/new'
ARGS = ['backtest', '--strategy', 'Q2.1', '--safety', 'builtin', '--db', DB,
        '--day', DAY, '--output', OUT]
# Fixed Git blob identities, not derived from the tested CLI or projection.
BLOBS = {
    'backtest_cache.py': 'c111625c014aae3e43a7f00c3d734c69e6c19528',
    'backtest_history.py': '85a10d686d40249f7251afda8af1f8268bc33a6f',
    GUI: '87a575f1fac357223b65a5e88ebccb2b5d0bbacb',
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
TABLES = {
    'rounds': 'id,start,end,market_id,target,final,provider,yes_name,raw',
    'samples': 'ts,sample_ms,round_id,market_id,target_price,reference_price,reference_event_ms,reference_recv_ms,reference_topic,spot_price,spot_event_ms,spot_recv_ms,book_update_ms,book_recv_ms,book_connected,reference_connected,spot_connected',
    'frames': 'id,recv_ms,topic,market_id,payload',
    'fee_history': 'id,recv_ms,market_id,fee_bps',
    'stream_events': 'id,recv_ms,stream,connected',
}


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _sha(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def _identity(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, _sha(path)


def _fixture(path, mutation='', first_start=D):
    # Deliberately sparse outside round one: never a positive replay input.
    with closing(sqlite3.connect(path)) as con:
        for table, columns in TABLES.items():
            con.execute(f'create table {table} ({columns})')
        con.execute("insert into stream_events values(1,?,'prediction',1)", (D*1000-3000,))
        for mid in range(1, 289):
            start = first_start + (mid-1)*300
            rid = f'btc-updown-5m-{start}'
            raw = dict(slug=rid, startsAt=start, endsAt=start+300,
                       variantData=dict(startPrice=50000, endPrice=50001, priceFeedProvider='CHAINLINK'),
                       markets=[dict(id=mid, outcomes=[dict(indexSet=1, name='Down'),
                                                     dict(indexSet=2, name='Up')])])
            con.execute('insert into rounds values(?,?,?,?,?,?,?,?,?)',
                        (rid,start,start+300,mid,50000,50001,'CHAINLINK','Down',json.dumps(raw)))
            ms = start*1000
            con.execute('insert into fee_history values(?,?,?,?)', (mid,ms-1000,mid,200))
            topic = f'predictOrderbook/{mid}'
            body = dict(topic=topic, data=dict(marketId=mid, updateTimestampMs=ms,
                                               bids=[[.4,8],[.39,10]], asks=[[.42,10]]))
            con.execute('insert into frames values(?,?,?,?,?)',
                        (mid,ms,topic,mid,zlib.compress(json.dumps(body).encode())))
            for sec in (range(-190,300) if mid == 1 else [0]):
                if sec in (5,6):
                    continue
                tick = ms + sec*1000 + 500
                con.execute('insert into samples values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            (start+sec,tick,rid if sec>=0 else 'warm',mid,50000,50000,tick,tick,
                             'chainlinkAssetPriceUpdate/1',50001,tick,tick,ms,ms,1,1,1))
        if mutation:
            for statement in mutation if isinstance(mutation,tuple) else (mutation,):
                con.execute(statement)
        con.commit()


def _project(app, cli=True):
    expected = {}
    for name, oid in BLOBS.items():
        src = ROOT/name
        _require(src.resolve() == src and src.is_file() and not src.stat().st_mode & 0o111, name)
        data = src.read_bytes()
        actual = hashlib.sha1(f'blob {len(data)}\0'.encode()+data).hexdigest()
        _require(actual == oid, (name, oid, actual))
        expected[name] = hashlib.sha256(data).hexdigest()
        (app/name).parent.mkdir(parents=True, exist_ok=True)
        (app/name).write_bytes(data)
    if cli:
        _require((ROOT/CLI).resolve() == ROOT/CLI, 'CLI link')
        expected[CLI] = _sha(ROOT/CLI)
        (app/CLI).write_bytes((ROOT/CLI).read_bytes())
    return expected


def _tree(app, expected):
    names = set(expected) | {'有效策略','有效策略/_原策略库'}
    paths = list(app.rglob('*'))
    _require(not app.is_symlink() and not any(p.is_symlink() for p in paths), 'link')
    diff = names ^ {str(p.relative_to(app)) for p in paths}
    _require(not diff, f'tree {diff}')
    for name, digest in expected.items():
        path = app/name
        _require(path.is_file() and path.stat().st_nlink == 1 and _sha(path)==digest,
                 f'digest {name}')


def _delivery(db, reports, active):
    _require(not active, 'active writer')
    _require(db.resolve()==db and db.is_file() and db.stat().st_nlink==1, 'input link')
    _require(list(db.parent.iterdir()) == [db], 'sidecar')
    _require(reports.resolve()==reports and not any(reports.iterdir()), 'output conflict')
    return _identity(db)


def _sandbox(root, args, probe=False, interpreter='/venv/bin/python', input_dir=None):
    base = Path(sys.base_prefix).resolve()
    alias = base.parent/'cpython-3.13-linux-x86_64-gnu'
    command = ['/usr/bin/bwrap','--die-with-parent','--new-session','--unshare-all','--clearenv',
               '--ro-bind','/usr/lib','/usr/lib','--ro-bind','/usr/lib64','/usr/lib64',
               '--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64','--dev','/dev',
               '--proc','/proc','--ro-bind',str(base),str(base),'--symlink',str(base),str(alias),
               '--ro-bind',str(ROOT/'.venv'),'/venv','--ro-bind',str(root/'app'),'/app',
               '--ro-bind',str(input_dir or root/'input'),'/input','--chdir','/app']
    for name in ('local','temp','reports'):
        command += ['--bind',str(root/name),'/'+name]
    for key,value in dict(HOME='/home/run', LOCALAPPDATA='/local', TMPDIR='/temp',
                          TZ='CST-8', LANG='C.UTF-8', OPENBLAS_NUM_THREADS='1').items():
        command += ['--setenv',key,value]
    command += ['--bind',str(root/'home'),'/home/run']
    if probe:
        command += ['--ro-bind',str(Path(__file__).resolve()),'/observer/check.py']
        if 'trace' in args:
            (root/'observation').mkdir(mode=0o700)
            command += ['--bind',str(root/'observation'),'/observation']
    return subprocess.run(command+[interpreter]+args, env={}, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, check=False)


def _readable(path, day):
    start = int(datetime.fromisoformat(day).replace(tzinfo=TZ).timestamp())
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=20)) as con:
        con.execute('BEGIN')
        for table, cols in TABLES.items():
            try:
                _require(con.execute('select type from pragma_table_list where name=?',
                                     (table,)).fetchone()==('table',), table)
                _require(con.execute(f'select {cols} from {table} limit 1').fetchone(), table)
            except sqlite3.Error as exc:
                raise ValueError(f'SELECT {table}: {exc}') from exc
        actual = con.execute('select start from rounds where start>=? and start<? order by start',
                             (start,start+86400)).fetchall()
        _require(actual==[(s,) for s in range(start,start+86400,300)], 'window')
        point = start*1000+110500
        for stream, span in [('reference',300000),('spot',120000)]:
            times = []
            for event,recv,sample,price in con.execute(
                    f'select {stream}_event_ms,{stream}_recv_ms,sample_ms,{stream}_price '
                    'from samples where sample_ms<=? order by sample_ms,ts',(point,)):
                if (price and math.isfinite(price) and price>0 and event and recv and
                        0<event<=recv<=sample and all(float(t).is_integer() for t in (event,recv,sample))
                        and (not times or event>times[-1])):
                    times.append(event)
            left = point-span
            pos = next((i for i in reversed(range(len(times))) if times[i]<=left), None)
            if pos is None or left-times[pos]>8000:
                raise ValueError(f'{stream} left {left}')
            for before,after in zip(times[pos:],times[pos+1:]+[point]):
                _require(after-before<=8000, f'{stream} gap {before} {after}')


def _levels(book, yes_up, side, buy, precision):
    yes = (side=='up') == yes_up
    raw = book['asks' if buy==yes else 'bids']
    return sorted([(float(p) if yes else round(1-float(p),precision),float(q)) for p,q,*_ in raw],
                  key=lambda pair:pair[0], reverse=not buy)


def _fok(levels, amount, bps, buy, limit):
    remaining, net, fees = amount, 0., 0.
    fills = []
    for price,depth in levels:
        if (price>limit+1e-12 if buy else price<limit-1e-12):
            break
        quantity = min(depth, remaining/price if buy else remaining)
        fee = bps/10000*min(price,1-price)*quantity
        fills.append((price,quantity,fee))
        net += quantity-fee/price if buy else price*quantity-fee
        remaining -= quantity*price if buy else quantity
        fees += fee
        if remaining<=1e-8:
            return net,fees,fills
    return None


def _source(t, anchor, source, recv, sample, limits, valid, used=True):
    if not used:
        return 'excluded'
    if source is None or valid is None or limits is None:
        return 'unknown'
    if not valid or not (source<=anchor<=t and source<=recv<=sample<=t):
        return 'reject'
    ages = (anchor-source,recv-source,t-recv)
    return 'reject' if any(cap is not None and age>cap for cap,age in zip(limits,ages,strict=True)) else 'ok'


def _pool_amount(member, raw, count, context, side):
    price,depth = context[side+'_ask'],context[side+'_ask_size']
    _require(price>0 and depth>0, 'unproven quote')
    res = count>=2 and price<=.78+1e-9
    cap = member['max_stake_res' if res else 'max_stake']
    low = member['min_stake']
    plan = max(low,min(cap,raw*(member['weight']*(1.05 if res else 1))))
    account = context['account']
    _require(account['daily_remaining_risk'] is None,'daily')
    caps = [plan,account['available_cash'],account['max_order_usdt'],depth*price/max(1,member['depth_multiplier'])]
    result = math.floor((min(caps)+1e-9)*100)/100
    return result if result>=low-1e-9 else None


def _exception(member, name, error, line, caller, field, account, continued, growth):
    _require(not growth, 'pool counter')
    _require(member in ('B4.0','B3.0','B1.0','A4.0') and name=='_f' and error=='TypeError'
             and (line,caller)==(19,89) and field is None and 'daily_remaining_risk' in account
             and account['daily_remaining_risk'] is None and continued, 'member exception')


class Offline(unittest.TestCase):
    def setUp(self):
        scratch = Path(os.environ['TMPDIR']).resolve(strict=True)
        self.assertEqual(scratch,Path.home()/'.hermes/profiles'/os.environ.get('HERMES_PROFILE',scratch.parents[1].name)/'cache/scratch')
        temp = tempfile.TemporaryDirectory(dir=scratch,prefix='TEST_FIXTURE-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for folder in ('input','reports','local','temp','home','app'):
            (self.root/folder).mkdir(mode=0o700)
        self.db = self.root/DB.lstrip('/')
        _fixture(self.db)
        self.manifest = _project(self.root/'app')
        self.before = _identity(self.db)
        self.addCleanup(self.assert_unchanged)

    def assert_unchanged(self):
        self.assertEqual(_identity(self.db),self.before)
        self.assertEqual(list(self.db.parent.iterdir()),[self.db])

    def preflight(self):
        _delivery(self.db,self.root/'reports',False)
        _tree(self.root/'app',self.manifest)
        proc = _sandbox(self.root,['-IB','/observer/check.py','preflight',DB,DAY],True)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertIn('READABLE',proc.stdout)

    def reject(self, args, status, reason, detail):
        self.preflight()
        proc = _sandbox(self.root,['-IB','/app/'+CLI]+args)
        self.assertEqual(proc.returncode,status,proc.stderr)
        self.assertEqual(proc.stdout,'')
        self.assertEqual(len(proc.stderr.splitlines()),1)
        self.assertTrue(proc.stderr.startswith(reason+' '+detail+' day='),proc.stderr)
        self.assertFalse(any((self.root/'reports').iterdir()))
        self.assertEqual(list((self.root/'local').rglob('*')),
                         [self.root/'local/BTCReplay'] if reason=='INPUT' else [])
        if reason=='INPUT':
            self.assertIn('fixture',proc.stderr)
        else:
            observed = _sandbox(self.root,['-IB','/observer/check.py','trace','/app/'+CLI,*args],True)
            self.assertEqual((observed.returncode,observed.stderr,observed.stdout),(status,proc.stderr,''))
            events = (self.root/'observation/events').read_text()
            self.assertNotIn('sqlite3.connect',events)
            for source in BLOBS:
                self.assertNotIn('/app/'+source,events)
            self.assertFalse(any((self.root/'local').iterdir()))
            self.assertFalse(any((self.root/'reports').iterdir()))

    def test_missing(self):
        self.reject(ARGS[:-2],2,'ARGUMENT','expected backtest and five pairs')

    def test_duplicate(self):
        self.reject(ARGS[:-2]+ARGS[1:3],2,'ARGUMENT','option set')

    def test_enum(self):
        self.reject(ARGS[:2]+['Q2']+ARGS[3:],2,'ARGUMENT','strategy/safety')

    def test_relative(self):
        self.reject(ARGS[:-1]+['relative'],1,'ENVIRONMENT','absolute canonical paths')

    def test_marker(self):
        self.reject(ARGS,1,'INPUT','fixture name')

    def test_outer_tree(self):
        app = self.root/'app'
        _tree(app,self.manifest)
        for name in self.manifest:
            if 'B5.0' in name or '_kelly_sizing' in name:
                path = app/name
                original = path.read_bytes()
                path.write_bytes(original+b' ')
                with self.assertRaisesRegex(ValueError,'digest'):
                    _tree(app,self.manifest)
                path.write_bytes(original)
        extra = app/'json.py'
        extra.touch()
        with self.assertRaisesRegex(ValueError,'tree'):
            _tree(app,self.manifest)
        extra.unlink()
        extra.symlink_to(app/GUI)
        with self.assertRaisesRegex(ValueError,'link'):
            _tree(app,self.manifest)

    def test_outer_delivery(self):
        reports = self.root/'reports'
        _delivery(self.db,reports,False)
        with self.assertRaisesRegex(ValueError,'active'):
            _delivery(self.db,reports,True)
        (reports/'new').mkdir()
        with self.assertRaisesRegex(ValueError,'output'):
            _delivery(self.db,reports,False)
        (reports/'new').rmdir()
        sidecar = Path(str(self.db)+'-wal')
        sidecar.touch()
        with self.assertRaisesRegex(ValueError,'sidecar'):
            _delivery(self.db,reports,False)
        sidecar.unlink()

    def test_outer_read(self):
        self.preflight()
        failed = _sandbox(self.root,['-IB','/observer/check.py','preflight',DB,DAY],True,'/absent')
        self.assertNotEqual(failed.returncode,0)
        self.assertIn('/absent',failed.stderr)
        for mutation,reason in [('drop table frames','frames'),('delete from rounds where market_id=2','window'),
                                ('update samples set reference_price=null where round_id="warm"','reference left'),
                                ('update samples set spot_price=null where round_id="warm"','spot left'),
                                ('','SELECT rounds')]:
            with self.subTest(reason=reason):
                other = self.root/'temp/TEST_FIXTURE.db'
                if mutation:
                    _fixture(other,mutation)
                else:
                    other.write_bytes(b'not a sqlite database')
                self.db.parent.rename(self.root/'saved')
                self.db.parent.mkdir()
                other.rename(self.db)
                try:
                    before = _delivery(self.db,self.root/'reports',False)
                    proc = _sandbox(self.root,['-IB','/observer/check.py','preflight',DB,DAY],True)
                    self.assertNotEqual(proc.returncode,0)
                    self.assertIn(reason,proc.stderr)
                    self.assertEqual(before,_identity(self.db))
                finally:
                    self.db.unlink()
                    self.db.parent.rmdir()
                    (self.root/'saved').rename(self.db.parent)

    def test_components(self):
        self.preflight()
        proc = _sandbox(self.root,['-IB','/observer/check.py','components'],True)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertIn('COMPONENTS OK',proc.stdout)

    def test_observed_marker(self):
        self.preflight()
        proc = _sandbox(self.root,['-IB','/observer/check.py','trace','/app/'+CLI,*ARGS],True)
        self.assertEqual(proc.returncode,1,proc.stderr)
        self.assertTrue(proc.stderr.startswith('INPUT fixture'),proc.stderr)
        self.assertEqual(proc.stdout,'')
        events = (self.root/'observation/events').read_text()
        for name in ('run_backtest','load_config','load_strategy_folder','load_safety','sqlite3.connect'):
            self.assertNotIn(name,events)
        self.assertFalse(any((self.root/'reports').iterdir()))

    def test_grammar_and_defense(self):
        self.preflight()
        proc = _sandbox(self.root,['-IB','/observer/check.py','defense'],True)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertIn('DEFENSE OK',proc.stdout)

    def test_source_stamps_and_settlement(self):
        for stream,keys in [('book',('updateTimestampMs','timestamp')),
                            ('reference',('publishTime','publish_time','timestamp')),('spot',('T','E'))]:
            self.assertIsNone(_stamp(stream,{}))
            for key in keys:
                self.assertEqual(_stamp(stream,{key:D*1000}),D*1000)
            self.assertIsNone(_stamp(stream,{keys[0]:None,keys[-1]:D*1000}))
        self.assertEqual(_stamp('book',{'timestamp':D}),D*1000)
        self.assertEqual(_settle(100,3,0,5,'up',10,10,False),(2.5,-.5,99.5))
        self.assertEqual(_settle(100,3,0,5,'down',10,9,True),(5,2,100))
        self.assertEqual(_settle(100,3,1,2,'down',10,11,False),(1,-2,98))
        self.assertEqual(_order(.6,.58,3,3,11001,[(.6,1),(.61,10)],200)[0],'fill')
        for remaining,levels,reason in [(10000,[(.6,10)],'too_close_to_expiry'),
                (11001,[(.4,10)],'flash_crash_below_min_ask'),
                (11001,[(.6,1),(.63,8)],'slippage_limit_cancelled'),
                (11001,[(.6,1)],'insufficient_buy_depth')]:
            self.assertEqual(_order(.6,.58,3,3,remaining,levels,200),(reason,None))

    def test_snapshot_lock(self):
        # Component only: compare identity tuples; no approval or target execution.
        from unittest.mock import patch
        with patch(__name__+'._sandbox') as launch:
            for name in ('test_fixture.sqlite','REAL_TRADING.sqlite','live_watch.sqlite'):
                with self.assertRaisesRegex(ValueError,'fixture|non-market'):
                    _bound_launch(self.root,Path('/input')/name,None,DAY,{},[],False)
            warm = {'reference':D*1000-189500,'spot':D*1000-9500}
            # Byte identity only; not a database, approval, or runnable argv.
            token = self.root/'temp/identity.bin'
            token.write_bytes(b'TEST_FIXTURE-1')
            lock = _binding(None,_identity(token),DAY,warm)
            token.write_bytes(b'TEST_FIXTURE-2')
            with self.assertRaisesRegex(ValueError,'binding'):
                _bound_launch(self.root,token,lock,DAY,warm,[],False)
            token.unlink()
            frozen = _binding(None,self.before,DAY,warm)
            _binding(frozen,self.before,DAY,warm)
            other = self.root/'temp/TEST_FIXTURE.sqlite'
            _fixture(other,'update fee_history set fee_bps=201 where id=1')
            for identity,date in [(_identity(other),DAY),(self.before,'2026-12-02')]:
                with self.assertRaisesRegex(ValueError,'binding'):
                    _binding(frozen,identity,date,warm)
            warm['spot'] += 1
            with self.assertRaisesRegex(ValueError,'binding'):
                _binding(frozen,self.before,DAY,warm)
            launch.assert_not_called()

    def test_multifill(self):
        trades,coverage,trace = [],[],{}
        cash = 100.
        path = self.root/'temp/TEST_FIXTURE.sqlite'
        _fixture(path,'update rounds set final=49999 where market_id%2=0')
        before = _identity(path)
        for index in range(10):
            stamp = D+index*300
            start = datetime.fromtimestamp(stamp,TZ).strftime('%Y-%m-%d %H:%M:%S')
            info = dict(start=start,round_id=f'btc-updown-5m-{stamp}')
            coverage.append(info)
            fee = .02*.4*5
            net = 5-fee/.6
            returned = 0. if index%2 else net
            trades.append(dict(info,status='closed',reason='settlement',side='up',cost=3.,
                               returned=returned,pnl=returned-3.,fees_usdt=fee,entry_bid=.58,entry_ask=.6))
            cash += returned-3.
            trace[str(stamp)] = [dict(time=start,amount=3.,side='up',net_shares=net)]
        summary = dict(conservative_available_cash=cash,known_net_profit=sum(t['pnl'] for t in trades),
                       fees_usdt=sum(t['fees_usdt'] for t in trades))
        records = dict(params=dict(day=DAY),summary=[summary],trades=trades,round_coverage=coverage,trace=trace)
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
            _ledger(db,records)
            for field in ('known_net_profit','fees_usdt'):
                original = summary[field]
                summary[field] = math.nextafter(original,math.inf)
                with self.assertRaisesRegex(AssertionError,field):
                    _ledger(db,records)
                summary[field] = original
        self.assertEqual(before,_identity(path))

    def test_shared_cache(self):
        self.test_native_observations('shared')

    def test_amount_events(self):
        self.test_native_observations('amounts')

    def test_native_observations(self,mode='observations'):
        self.preflight()
        proc = _sandbox(self.root,['-IB','/observer/check.py',mode],True)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertIn('OBSERVATIONS OK',proc.stdout)

    def test_late_stages(self):
        self.preflight()
        proc = _sandbox(self.root,['-IB','/observer/check.py','stages'],True)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertIn('STAGES OK',proc.stdout)

    def test_independent_source(self):
        for recv,expected in [(9900,'ok'),(9901,'reject')]:
            self.assertEqual(_source(10000,10000,7000,recv,9950,(3000,2900,100),True),expected)
        for source,expected in [(7000,'ok'),(6999,'reject'),(None,'unknown')]:
            self.assertEqual(_source(10000,10000,source,9900,9950,(3000,3000,100),True),expected)
        self.assertEqual(_source(10000,7000,7000,7100,7200,(0,100,None),True),'ok')
        self.assertEqual(_source(10000,7000,7000,7100,10001,(0,100,None),True),'reject')
        self.assertEqual(_source(10000,7000,7000,7100,7200,None,None),'unknown')
        self.assertEqual(_source(10000,7000,7000,7100,7200,None,None,False),'excluded')

    def test_call_evidence_component(self):
        # Event parser unit test only. These are not process observations.
        key = [Q,'fixture',D,D*1000+180500]
        records = [[GUI,'load_safety',637,'return',[],{'builtin':True},None],
                   ['backtest_cache.py','ensure_round_cache',543,'return',[],{'workers':1},[None,[],{}]]]
        for mid in ('B4.0','B3.0','B1.0','A4.0','E1.0'):
            name = 'B5.0' if mid=='E1.0' else mid
            source = '/app/有效策略/'+name+'_fixture.py'
            records.append([source,'decide',117,'call',[['_pool_engine.py','decide',266]],
                            dict(key=key,member=mid),None])
        source = records[2][0]
        data = dict(key=key,member='B4.0',x=None,rr=None,native_account=True,depth=8,bps=200,
                    s='up',a=.6,pw=.99,lo_s=1.8,hi_s=4.5,mul=13.5,pa=.72,pk=.20,
                    account=dict(available_cash=100,max_order_usdt=5,daily_remaining_risk=None))
        stack = [[Path(source).name,'_kelly',89],[Path(source).name,'b4',113]]
        records.extend([[source,'_f',19,'exception',stack,data,'TypeError'],
                        [source,'_f',20,'return',stack,data,None],
                        [source,'_kelly',90,'line',stack[1:],data,None],
                        [source,'_kelly',94,'return',stack[1:],data,3.84]])
        path = self.root/'TEST_FIXTURE.events'
        def check(rows):
            path.write_text(''.join(json.dumps(row)+'\n' for row in rows))
            _check_calls(path)
        with self.assertRaises(ValueError):
            check(records)
        for bad in (records[:6]+records[7:],records[:-1],records[:-1]+[records[-1][:-1]+[3.85]]):
            with self.assertRaises((ValueError,AssertionError)):
                check(bad)
        data['native_account'] = False
        with self.assertRaises(ValueError):
            check(records)

    def test_member_counterexamples(self):
        event = ['B4.0','_f','TypeError',19,89,None,{'daily_remaining_risk':None},True,0]
        _exception(*event)
        for index,value in enumerate(['E1.0','_fsp','ValueError',20,88,0,{},False,1]):
            altered = event.copy()
            altered[index] = value
            with self.assertRaises(ValueError):
                _exception(*altered)


def _compare(left, right, key='Q'):
    if type(left) is not type(right):
        raise AssertionError((key,type(left),type(right)))
    if isinstance(left,dict):
        _require(left.keys()==right.keys(),(key,left.keys()^right.keys()))
        for field in left:
            _compare(left[field],right[field],f'{key}.{field}')
    elif isinstance(left,list):
        _require(len(left)==len(right),(key,len(left),len(right)))
        for i,(one,two) in enumerate(zip(left,right)):
            _compare(one,two,f'{key}[{i}]')
    elif left!=right:
        raise AssertionError((key,left,right))


def _projection(folder, count):
    params = json.loads((folder/'parameters.json').read_text())
    profiles = params.pop('profiles')
    _require(len(profiles)==count and len({p['name'] for p in profiles})==count,'registration')
    pool, = [p for p in profiles if p['name']==Q]
    _require(params['coverage_mode']=='window' and params['_disable_round_cache'] is True
             and params['parallel_backtest'] is False and params['_isolated_report_root']==OUT,'config')
    result = dict(params=params,pool=pool)
    for table in ('summary','round_coverage','trades'):
        with (folder/(table+'.csv')).open(encoding='utf-8-sig') as handle:
            result[table] = [row for row in csv.DictReader(handle) if row.get('strategy',Q)==Q]
    result['trace'] = json.loads((folder/'traces'/(Q.replace('.','')+'.json')).read_text())
    _require(len(result['round_coverage'])==len(result['trades'])==288 and len(result['summary'])==1
             and all(row['window_complete']=='True' for row in result['round_coverage'])
             and int(result['summary'][0]['closed_rounds'])>0
             and int(result['summary'][0]['uncertain_rounds'])==0,'coverage')
    return result


def _kelly_amount(ctx,side,ask,pw,lo,hi,mul,pa,pk,*,observed):
    gross = 1./ask
    fee = ctx['fee_rate_bps']/10000*min(ask,1-ask)*gross
    be = max(ask,1./(gross-fee/ask))
    edge = pw-be
    if edge<=0:
        return None
    fraction = edge/max(.18,1-be)
    scale = max(.45,1-pk*max(0.,ask-pa)/.14)
    raw = min(hi,max(lo,mul*fraction*scale))
    account = ctx['account']
    depth = ctx[side+'_ask_size']
    _require(account['daily_remaining_risk'] is None and depth>0,'account/depth')
    caps = [raw,hi,account['available_cash'],account['max_order_usdt'],depth*ask/1.25]
    _require(observed['be']==be and observed['raw']==raw and observed['lim']==caps,'member caps')
    cap = min(caps)
    amount = math.floor(cap*100+1e-9)/100
    return amount if amount>=lo else None


def _ledger(db, records):
    # Independent replay of the reported pool fills only. Excluded attempts, shadows,
    # opening metadata and freshness require the separate same-process use audit.
    cash = 100.
    pnls,charges = [],[]
    expected = int(datetime.fromisoformat(records['params']['day']).replace(tzinfo=TZ).timestamp())
    for trade,coverage in zip(records['trades'],records['round_coverage'],strict=True):
        row = db.execute('SELECT id,market_id,target,final,yes_name,raw FROM rounds WHERE start=?',
                         (expected,)).fetchone()
        rid,mid,target,final,yes,raw = row
        key = str(expected)
        start = datetime.fromtimestamp(expected,TZ).strftime('%Y-%m-%d %H:%M:%S')
        _require(trade['round_id']==coverage['round_id']==rid and trade['start']==coverage['start']==start,
                 ('round',key))
        expected += 300
        if trade['status']=='no_entry':
            _require(key not in records['trace'] and not float(trade['cost'] or 0),('no_entry',key))
            continue
        _require(trade['status']=='closed' and trade['reason']=='settlement',('closed',key))
        buy = records['trace'][key][0]
        decision = int(datetime.fromisoformat(buy['time']).replace(tzinfo=TZ).timestamp())*1000+500
        market, = [m for m in json.loads(raw)['markets'] if int(m['id'])==mid]
        speed = market.get('speedBump') or {}
        delay = speed.get('delayMs') or 0
        if speed.get('liveFrom') and speed.get('liveDelayMs') is not None:
            live = datetime.fromisoformat(speed['liveFrom'].replace('Z','+00:00'))
            if live.timestamp()<=int(key):
                delay = speed['liveDelayMs']
        arrival = decision+max(1000,int(delay))
        def quote(t,buy_side):
            stamp,blob = db.execute('SELECT recv_ms,payload FROM frames WHERE market_id=? AND topic=? '
                                    'AND recv_ms<=? ORDER BY recv_ms DESC,id DESC LIMIT 1',
                                    (mid,f'predictOrderbook/{mid}',t)).fetchone()
            event,flag = db.execute("SELECT recv_ms,connected FROM stream_events WHERE stream='prediction' "
                                    'AND recv_ms<=? ORDER BY recv_ms DESC,id DESC LIMIT 1',(t,)).fetchone()
            _require(flag==1 and event<stamp and t-stamp<=1500,('session',key,t))
            return _levels(json.loads(zlib.decompress(blob))['data'],yes.lower() in ('up','涨','上涨'),
                           trade['side'],buy_side,int(market.get('decimalPrecision',4)))
        bps, = db.execute('SELECT fee_bps FROM fee_history WHERE market_id=? AND recv_ms<=? '
                          'ORDER BY recv_ms DESC,id DESC LIMIT 1',(mid,arrival)).fetchone()
        ask,bid = quote(decision,True)[0][0],quote(decision,False)[0][0]
        amount = buy['amount']
        status,fill = _order(ask,bid,amount,cash,expected*1000-arrival,quote(arrival,True),bps)
        _require(status=='fill' and buy['side']==trade['side'] and amount<=5,(key,status))
        if fill is None:
            raise ValueError(('FOK',key))
        net,fee,levels = fill
        returned,pnl,cash = _settle(cash,amount,0.,net,trade['side'],target,final,False)
        pnls.append(pnl)
        charges.append(fee)
        _compare(net,buy['net_shares'],key+'.shares')
        for field,value in dict(cost=amount,returned=returned,pnl=pnl,fees_usdt=fee,
                                entry_bid=bid,entry_ask=levels[0][0]).items():
            _compare(float(value),float(trade[field]),key+'.'+field)
    for field,value in dict(conservative_available_cash=cash,known_net_profit=sum(pnls),fees_usdt=sum(charges)).items():
        _compare(value,float(records['summary'][0][field]),field)


POOL_FILE = '/app/有效策略/_pool_engine.py'
Q_FILE = '/app/有效策略/'+Q+'.py'
WINDOWS = {'B4.0':(135,248),'B3.0':(110,235),'B1.0':(175,265),'A4.0':(135,248),'E1.0':(150,248)}
MEMBER_FILES = {mid:next('/app/'+p for p in BLOBS if Path(p).name.startswith(
    ('B5.0' if mid=='E1.0' else mid)+'_')) for mid in WINDOWS}
VIEW_FUNCS = set(('at current change value_at_ms _raw_value_at_ms fair_spot realized_volatility slope '
                  'points values has_continuous continuous_seconds spot_basis_median segment_id').split())


def _uses(path):
    first = {}
    bns_call = bns_result = points = None
    # A runs may have primed shared History/view caches in another profile.
    # Track the actual producer, but compare the Q uses, not its caller's name.
    producers = {}
    boundary = None
    children = []
    current_round = None
    with path.open() as stream:
        for text in stream:
            record = json.loads(text)
            if len(record)!=7:
                continue
            source,name,line,event,stack,data,value = record
            key = data.get('key')
            if not key:
                continue
            if current_round!=key[1:3]:
                _require(boundary is None,'unfinished cache origin')
                first.clear()
                producers.clear()
                current_round = key[1:3]
            context = source=='/app/'+GUI and name in ('spot_context','statistical_features','book_view')
            compound = context or (name=='spot_basis_median' and 'stream' in data)
            if compound and event=='call':
                _require(boundary is None,'nested cache origin')
                boundary = (source,name,key,stack,data)
                children = []
            member = data.get('member')
            if key[0]==Q:
                if name=='_bns' and event=='call':
                    _require(bns_call is bns_result is None and source==MEMBER_FILES.get(member),
                             ('bns origin call',key,member))
                    bns_call = (key,member,source,stack,data)
                if name=='points' and event=='return' and stack and stack[0][1]=='_bns':
                    _require(bns_call and bns_call[:2]==(key,member) and stack[1:]==bns_call[3]
                             and data['stream']=='reference' and data['view_ms']==key[-1]
                             and data['window_seconds']==bns_call[4]['window_seconds'] and points is None,
                             ('bns origin points',key,member))
                    points = len(value)
                if 'bns_used' in data:
                    _require(bns_result==(key,member,source,data['bns_used']),('bns origin consumption',key,member))
                    bns_result = None
            if event!='return':
                continue
            cache = None
            if context:
                flow = 'spot' if name=='spot_context' else 'reference'
                anchor = data['ms']
                cache = (name,anchor,data.get('price'))
            elif name in ('book','ref','fee') and source=='/app/'+GUI:
                flow = {'book':'prediction','ref':'reference','fee':'fee'}[name]
                anchor = data['ms']
                if name in ('book','ref'):
                    cache = (name,anchor)
                    _require(data['reuse']==(line in (237,459)),'history origin line')
            elif 'stream' in data:
                flow = data['stream']
                _require(flow!='unknown','unbound view')
                anchor = data.get('stamp_ms',data['view_ms'])
                if name=='at':
                    anchor -= data['seconds_ago']*1000
                if name in ('spot_basis_median','realized_volatility','slope'):
                    cache = (name,flow,anchor,data['window_seconds'],data.get('min_samples'),data.get('max_age_ms'))
                    data['reuse'] = line in (236,199,275)
            elif name=='_bns' and key[0]==Q:
                flow,anchor = 'reference',key[-1]
                if bns_call is None or bns_call[:4]!=(key,member,source,stack):
                    raise ValueError(('bns origin',key,member))
                before = bns_call[4]
                ek = [before['tag'],before['window_seconds'],(anchor-key[2]*1000)//5000]
                bucket = (key[1],member,*ek)
                hit = before['cache'][0]==ek
                _require(data['ek']==ek and hit==(line==57) and hit==(bucket in first),
                         ('bns origin bucket',key,member))
                if hit:
                    _require(points is None and before['cache']==data['cache']==[ek,value]
                             and first[bucket][1]==value,('bns reuse',key,member))
                elif line==59:
                    # Insufficient samples: no write, unlike a cached None at line 76.
                    _require(points is not None and points<16 and value is None
                             and before['cache']==data['cache'],('bns origin short',key,member))
                else:
                    _require(line==76 and points is not None and points>=16 and data['cache']==[ek,value],
                             ('bns origin write',key,member))
                    first[bucket] = (anchor,value)
                data.update(reuse=hit,origin=first[bucket][0] if hit else anchor)
                bns_result = (key,member,source,value)
                bns_call = points = None
            elif name=='_fsp' and key[0]==Q:
                flow,anchor = 'basis',key[-1]
                bucket = (key[1],data['member'],data['ek'])
                if line==35:
                    _require(bucket in first and first[bucket][1]==value,'unbound reuse')
                else:
                    first[bucket] = (anchor,value)
                data['origin'] = first[bucket][0]
                data['reuse'] = line==35
            else:
                continue
            if compound:
                if boundary is None or boundary[:4]!=(source,name,key,stack):
                    raise ValueError(('cache origin call',name,key))
                if context:
                    data['reuse'] = boundary[4]['hit']
                    _require(boundary[4]['ms']==anchor and (name!='statistical_features' or
                             data['reuse']==(line==252)),'context origin')
                boundary = None
            fields = ('member','market','selected','sample_key','bounds','view_ms','max_age_ms',
                      'max_age_seconds','seconds_ago','seconds','window_seconds','min_samples',
                      'reuse','cache','origin','ek','price')
            use = dict(key=key,function=name,stream=flow,q=anchor,source=source,line=line,
                       stack=stack,result=value,**{k:data[k] for k in fields if k in data})
            if cache is not None:
                _require(data['reuse']==(cache in producers),('cache origin',key,cache))
                if not data['reuse']:
                    if context:
                        required = 'segment_id' if name=='book_view' else 'current'
                        _require(any(u['function']==required and u['stream']==flow and u['view_ms']==anchor for u in children),
                                 ('missing context origin',key,name))
                    producers[cache] = (use,children if compound else [])
                elif compound:
                    _require(not children,'unexpected cache dependencies')
                original,deps = producers[cache]
                for field in ('market','selected','sample_key','bounds','result'):
                    _compare(original.get(field),use.get(field),f'{name} origin.{field}')
                use.update(origin=original['key'],producer_line=original['line'],producer_stack=original['stack'])
                if key[0]==Q:
                    for child in deps:
                        # Attach the producer's inner query to this consumer, not to
                        # the independent profile that first populated the cache.
                        prefix = child['stack'][:len(child['stack'])-len(original['stack'])]
                        logical = dict(child,key=key,stack=prefix+stack,via=original['key'])
                        logical.pop('member',None)
                        if 'member' in data:
                            logical['member'] = data['member']
                        yield logical
            if boundary:
                _require(key==boundary[2] and stack[-len(boundary[3]):]==boundary[3],'cache origin stack')
                children.append(use)
            elif key[0]==Q:
                yield use
    _require(boundary is None,'unfinished cache origin')
    _require(bns_call is bns_result is None,'unfinished bns origin')


def _check_uses(path,facts):
    _require(isinstance(facts,list) and facts,'no use evidence')
    logical = []
    for index,(use,fact) in enumerate(zip(_uses(path),facts,strict=True)):
        _require(isinstance(fact,dict) and fact.get('verdict') in ('ok','excluded') and
                 fact.get('evidence'),('use evidence',index))
        _compare(use,fact.get('use'),f'use[{index}]')
        # Physical traces and evidence references are run-local. Compare the
        # resolved producer branch, ordered dependencies and audited decisions.
        use = use.copy()
        use.pop('via',None)
        if 'producer_line' in use:
            use['line'] = use.pop('producer_line')
            for field in ('producer_stack','reuse','origin'):
                del use[field]
        logical.append(dict(use=use,verdict=fact['verdict']))
    return logical


def _pool_checks(path):
    expected = []
    called = set()
    active = ready = landing = completed = None
    ctx,counters,plans,rollbacks,amounts = {},{},{},[],{}
    account = tick = stage = decision = quality = None
    refs = []
    count = 0
    with path.open() as stream:
        for index,text in enumerate(stream,1):
            row = json.loads(text)
            if len(row)!=7:
                continue
            source,name,line,event,stack,data,value = row
            key = data.get('key')
            if not key or key[0]!=Q:
                continue
            mid = data.get('member')
            where = (index,key,name,event,mid)
            gui = source=='/app/'+GUI
            if tick is not None:
                _require(tick==key,('unfinished signal',where,stage))
            if gui and name=='simulate_round' and event=='line':
                if stage=='eligible':
                    _require(line==818,('missing decision book',where))
                if line==817:
                    _require(stage is None and landing is None,where)
                    profile = data['p']
                    if profile['entry_start']<=data['elapsed']<=profile['entry_end']:
                        tick,stage = key,'eligible'
                elif line==818:
                    _require(stage=='eligible',where)
                    stage = 'book'
                elif line==819:
                    _require(stage in ('empty','quoted'),('decision book return',where))
                    if stage=='empty':
                        tick = stage = None
                    else:
                        stage = 'accepted'
                elif line==820:
                    _require(stage=='accepted',where)
                    stage = 'account'
                elif line==821:
                    _require(stage=='funded',where)
                    stage = 'signal'
                elif line==822:
                    _require(stage=='returned' and decision==data['entry_plan'],('signal consumption',where,stage))
                    account = tick = stage = decision = quality = None
            if gui and name=='book' and event=='return' and stack==[[GUI,'simulate_round',818]]:
                _require(stage=='book' and data['ms']==key[-1],where)
                stage = 'empty' if value[0] is None else 'quoted'
            if name=='build_account_context' and event=='return' and stack==[[GUI,'simulate_round',820]]:
                _require(stage=='account' and value.get('daily_remaining_risk','missing') is None,where)
                account,stage = value,'funded'
            if gui and name=='signal' and event=='call':
                _require(stage=='signal' and stack==[[GUI,'simulate_round',821]]
                         and data['account']==account and data['s']['_ms']==key[-1],where)
                refs,stage = [],'refs'
            if gui and name=='ref' and event=='return' and stack and stack[0][:2]==[GUI,'signal']:
                _require(stage=='refs' and stack[0][2]==(717 if not refs else 719),where)
                refs.append(value)
            if gui and name=='strategy_context' and stack[:1]==[[GUI,'signal',725]]:
                if event=='call':
                    _require(stage=='refs' and len(refs)==2 and None not in refs,where)
                    stage = 'context'
                elif event=='return':
                    _require(stage=='context' and ready is active is landing is None and account==value['account'],where)
                    quality = value['data_quality']
                    stage = 'ready' if quality['ready'] else 'unready'
                    if quality['ready']:
                        ready = key
            if source==POOL_FILE and name=='decide' and event=='call':
                ctx = data['context']
                _require(key==ready and active is None and stack[:2]==[[GUI,'signal',728],[GUI,'simulate_round',821]]
                         and data['native_account'] and ctx['elapsed']==(key[-1]-key[2]*1000)/1000,where)
                ready,active = None,key
                counters = ctx['state']['session'].get('_pool_member_errors',{})
                plans,rollbacks,amounts = {},[],{}
                expected = []
                for member,(lo,hi) in WINDOWS.items():
                    if not lo<=ctx['elapsed']<=hi:
                        continue
                    actions = [(MEMBER_FILES[member],'decide',266)]
                    if member=='E1.0':
                        actions = [(Q_FILE,'_e1_price_scaled_params',264),*actions,
                                   (Q_FILE,'_e1_night_hardened_post',272)]
                    for file,fn,at in actions:
                        expected.extend((member,file,fn,at,kind) for kind in ('call','return'))
                continue
            if name in ('decide','_e1_price_scaled_params','_e1_night_hardened_post') and source!=POOL_FILE:
                _require(active==key and stack and stack[0][:2]==['_pool_engine.py','decide']
                         and stack[1:]==[[GUI,'signal',728],[GUI,'simulate_round',821]]
                         and expected and expected.pop(0)==(mid,source,name,stack[0][2],event),where)
                if name=='decide':
                    _require(data['native_account'],where)
                    if event=='return':
                        called.add(mid)
                        plans[mid] = value
                        if mid!='E1.0':
                            _require((value or {}).get('amount')==amounts.get(mid),('member amount',where))
                if name=='_e1_night_hardened_post':
                    if event=='call':
                        _require(data['plan']==plans[mid],where)
                    else:
                        plans[mid] = value
            if name=='_kelly' and mid in WINDOWS and mid!='E1.0':
                _require(active==key and data['native_account'] and data['account']==account,
                         ('kelly account',where))
                if event=='return':
                    _require(source==MEMBER_FILES[mid] and mid not in amounts,where)
                    amounts[mid] = value
            if source==POOL_FILE and name=='_rollback_member_sent' and event=='return':
                _require(active==key,where)
                rollbacks.append(data['rollback'])
            if source==POOL_FILE and name=='decide' and event=='return':
                _require(active==key and not expected and stack[:2]==[[GUI,'signal',728],[GUI,'simulate_round',821]],where)
                _require(data['context']['state']['session'].get('_pool_member_errors',{})==counters=={},'counter')
                signals = [(m,p) for m,p in plans.items() if p]
                candidates = data['candidates']
                _require([(m['id'],p) for m,p,*_ in candidates]==signals,where)
                veto = len({p['side'] for _,p in signals})>1
                rollback = [m for m,p in signals]
                if signals and not veto:
                    member,plan,*_ = candidates[0]
                    raw = plan.get('amount',member['min_stake'])
                    final = _pool_amount(member,raw,len(signals),ctx,plan['side'])
                    rollback = rollback[1:]+([member['id']] if final is None else [])
                    _require((value or {}).get('amount')==final,where)
                    if value:
                        _require(value['side']==plan['side'],where)
                        landing = (key,value)
                else:
                    _require(value is None,where)
                _require(rollbacks==rollback and completed is None,where)
                completed = (key,value)
                active = None
                count += 1
            if gui and name=='signal' and event=='return':
                _require(stack==[[GUI,'simulate_round',821]],where)
                if line==718:
                    _require(stage=='refs' and len(refs)==1 and value==[None,None]
                             and (refs[0] is None or data['s']['target_price'] is None),where)
                elif line==720:
                    _require(stage=='refs' and len(refs)==2 and refs[0] is not None and refs[1] is None
                             and value==[None,None] and data['s']['target_price'] is not None,where)
                elif line==727:
                    _require(stage=='unready' and value[0] is None and value[1]['data_quality']==quality,where)
                else:
                    _require(line==730 and stage=='ready' and completed==(key,value[0]),where)
                completed,decision,stage = None,value[0],'returned'
            if landing and name=='simulate_round' and event=='line':
                _require(key==landing[0] and data['entry_plan']==landing[1],where)
                if line==832:
                    p = data['p']
                    if not p['min_entry_ask']<=data['ask_p']<=p['max_entry_ask'] or data['ask_p']-data['bid_p']>p['max_spread']:
                        landing = None
                elif line==841:
                    _require(data['amount']==landing[1]['amount'],('landing amount',where))
                    landing = None
    _require(stage is tick is active is ready is landing is completed is None and count and called==set(WINDOWS),'incomplete pool evidence')
    return count


def _check_calls(path):
    pools = _pool_checks(path)
    direct = {'B4.0':113,'B3.0':112,'B1.0':115,'A4.0':116}
    builtin = cached_off = False
    pending = sizing = None
    with path.open() as stream:
        for index,text in enumerate(stream,1):
            record = json.loads(text)
            if len(record)==2:
                continue  # exec / connect audit record
            source,name,line,event,stack,data,value = record
            if name=='load_safety' and event=='return':
                builtin = data['builtin']
            if name=='ensure_round_cache' and event=='return':
                cached_off = value==[None,[],{}] and data['workers']==1
            if data.get('key',[None])[0]!=Q or '/有效策略/' not in source:
                continue
            mid = data.get('member')
            where = (index,source,line,data['key'],mid)
            if name=='_kelly' and mid in direct:
                _require(source==MEMBER_FILES[mid] and stack[0]==[Path(source).name,mid[:2].lower(),direct[mid]]
                         and data['native_account'] and data['account'].get('daily_remaining_risk','missing') is None,where)
                if event=='call':
                    _require(sizing is None,where)
                    sizing = (mid,data['key'],stack,data['account'])
                _require(sizing==(mid,data['key'],stack,data['account']),where)
            if event=='exception':
                if sizing is None:
                    raise ValueError(where)
                _require(mid in direct and source==MEMBER_FILES[mid] and sizing[:3]==(mid,data['key'],stack[1:])
                         and stack[0]==[Path(source).name,'_kelly',89] and pending is None,where)
                _require(name=='_f' and value=='TypeError' and line==19 and data['x'] is None,where)
                pending = (mid,data['key'],'catch')
            elif pending and name=='_f' and event=='return' and pending[2]=='catch':
                _require(line==20 and value is None and pending[:2]==(mid,data['key'])
                         and source==MEMBER_FILES[mid] and sizing and stack[1:]==sizing[2]
                         and stack[0]==[Path(source).name,'_kelly',89],where)
                pending = (mid,data['key'],'resume')
            elif pending and name=='_kelly' and event=='line' and line==90:
                _require(pending==(mid,data['key'],'resume') and data['rr'] is None,where)
                pending = (mid,data['key'],91)
            elif pending and name=='_kelly' and event=='line' and line in (91,92,93,94):
                _require(pending==(mid,data['key'],line),where)
                pending = (mid,data['key'],line+1)
            elif name=='_kelly' and event=='return' and mid in direct:
                _require(pending==(mid,data['key'],95) and line==94 and data['native_account'],where)
                ctx = {'account':data['account'],'fee_rate_bps':data['bps'],data['s']+'_ask_size':data['depth']}
                amount = _kelly_amount(ctx,*(data[k] for k in ('s','a','pw','lo_s','hi_s','mul','pa','pk')),observed=data)
                _compare(amount,value,str(where))
                pending = sizing = None
            elif name=='decide' and source==POOL_FILE and event=='return':
                context = data['context']
                _require(not context['state']['session'].get('_pool_member_errors') and not pending,where)
                if value:
                    candidates = data['candidates']
                    member,plan,*_ = candidates[0]
                    raw = plan.get('amount',member['min_stake'])
                    final = _pool_amount(member,raw,len(candidates),context,plan['side'])
                    meta = value['metadata']
                    _require(meta['pool_owner']==member['id'] and meta['pool_raw_amt']==round(raw,2)
                             and meta['pool_agree']==[item[0]['id'] for item in candidates]
                             and final==meta['pool_final_amt']==value['amount'],('pool metadata',where))
    _require(builtin and cached_off and pending is sizing is None,'call evidence')
    return pools


def _snapshot_name(snapshot):
    _require(snapshot.is_absolute() and 'TEST_FIXTURE' not in snapshot.name.upper(),'fixture')
    _require(snapshot.name.lower() not in ('real_trading.sqlite','live_watch.sqlite'),'non-market')


def _binding(frozen,identity,day,warmup):
    current = (identity,day,json.dumps(warmup,sort_keys=True,allow_nan=False))
    _require(frozen is None or current==frozen,'snapshot/day/warmup binding')
    return current


def _bound_launch(folder,snapshot,frozen,day,warmup,args,observe):
    _snapshot_name(snapshot)
    _require(list(snapshot.parent.iterdir())==[snapshot] and not snapshot.is_symlink(),'sidecar')
    _binding(frozen,_identity(snapshot),day,warmup)
    return _sandbox(folder,args,observe,input_dir=snapshot.parent)


def _formal(root, snapshot, day, review, digests, audit):
    """Manual independent validation only; review binds provenance, audit consumes per-use evidence.

    review must reject missing source, static delivery, market/time or warmup evidence.
    audit must reject unproved uses and return ordered Q facts, not a pass flag.
    Never called by discovery; root must be new and private, kept for inspection.
    """
    _snapshot_name(snapshot)
    root.mkdir(mode=0o700)
    baseline = facts = frozen = None
    for label in ('N','A1','A2','N.trace','A1.trace','A2.trace','B','B.trace'):
        folder = root/label
        folder.mkdir(mode=0o700)
        for part in ('home','local','temp','reports','app'):
            (folder/part).mkdir(mode=0o700)
        approval = review(snapshot,day)
        identity = _delivery(snapshot,folder/'reports',approval['active'])
        _require(identity[-1]==approval['sha256'] and day==approval['day'] and
                 all(approval[k] for k in ('source','metadata','timing','warmup','delivery','mode')),'evidence')
        _require(identity[-1]!='bd43e26602f29bb4fa623510b4a307488bcb2b7cd1f5c727b1f9a16eda453003','fixture')
        original = not label.startswith('B')
        trace = label.endswith('.trace')
        negative = label.startswith('N')
        expected = _project(folder/'app',not original)
        _tree(folder/'app',expected)
        _compare(digests,[_sha(ROOT/CLI),_sha(Path(__file__))],'candidate')
        database = '/input/'+snapshot.name
        frozen = _binding(frozen,identity,day,approval['warmup'])
        def launch(args, observe):
            return _bound_launch(folder,snapshot,frozen,day,approval['warmup'],args,observe)
        check = launch(['-IB','/observer/check.py','preflight',database,day],True)
        (folder/'preflight.txt').write_text(repr(check))
        _require(check.returncode==0 and _identity(snapshot)==identity,'preflight')
        args = ['-B','-E','-s','/app/'+GUI,'--headless','--db',database]
        if not negative and original:
            args += ['--day',day,'--output',OUT]
            config = dict(strategy_folder='/app/有效策略',database=database,day=day,output=OUT,
                          profiles=[],beijing_hours=[],safety_folder='',safety_policy_file='',
                          safety_policy_path='',last_data_dir='',last_strategy_dir='',last_safety_dir='',
                          coverage_mode='window',parallel_backtest=False,_disable_round_cache=True,
                          _isolated_report_root=OUT,initial_cash=100.,latency_ms=1000,
                          signal_max_age_seconds=2,fee_bps_override=None,slippage_bps=200)
            (folder/'local/BTCReplay').mkdir()
            (folder/'local/BTCReplay/settings.json').write_text(json.dumps(config))
            (folder/'reports/new').mkdir()
        elif not original:
            args = ['-IB','/app/'+CLI,*ARGS[:6],database,'--day',day,'--output',OUT]
        if trace:
            idx = args.index('/app/'+(GUI if original else CLI))
            args[idx:idx] = ['/observer/check.py','trace']
        proc = launch(args,trace)
        (folder/'receipt.txt').write_text(repr((proc,identity,expected,digests,day,approval['warmup'])))
        _require(_identity(snapshot)==identity and list(snapshot.parent.iterdir())==[snapshot],'identity')
        _tree(folder/'app',expected)
        settings = json.loads((folder/'local/BTCReplay/settings.json').read_text())
        if negative:
            _require(proc.returncode!=0 and '未配置策略文件夹' in proc.stderr and 'line 2135' in proc.stderr
                     and not settings['profiles'] and not settings['strategy_folder'] and not any((folder/'reports').iterdir()),'N')
            if trace:
                calls = (folder/'observation/events').read_text()
                _require('load_config' in calls and not any(k in calls for k in ('run_backtest','load_strategy_folder','load_safety')),'N calls')
            continue
        _require(proc.returncode==0 and (original or proc.stdout.startswith('REPLAYED ')),label)
        report, = (folder/'reports/new').iterdir()
        count = 6 if original else 1
        current = _projection(report,count)
        verify = launch(['-IB','/observer/check.py','ledger',database,str(count)],True)
        (folder/'ledger.txt').write_text(repr(verify))
        _require(verify.returncode==0 and verify.stdout=='LEDGER OK\n' and
                 _identity(snapshot)==identity,'ledger')
        (folder/'hashes.json').write_text(json.dumps({str(p.relative_to(report)):_sha(p) for p in report.rglob('*') if p.is_file()}))
        if baseline is None:
            baseline = current
        _compare(baseline,current,label)
        if trace:
            _check_calls(folder/'observation/events')
            observed = audit(snapshot,approval,current,folder/'observation/events')
            logical = _check_uses(folder/'observation/events',observed)
            (folder/'observation/uses.json').write_text(json.dumps(observed,ensure_ascii=False))
            if facts is None:
                facts = logical
            _compare(facts,logical,label+'.uses')


def _observe(script, argv):
    # Read-only probe. Stream snapshots so a day's book queries need not stay in RAM.
    sys.argv = [script,*argv]
    if script.endswith(GUI):
        sys.path[0] = '/app'
    with Path('/observation/events').open('x') as stream:
        def audit(event, args):
            if event=='sqlite3.connect' or (event=='exec' and args[0].co_filename.startswith('/app/')):
                stream.write(json.dumps([event,args[0] if event!='exec' else args[0].co_filename])+'\n')
        sys.addaudithook(audit)
        sys.settrace(_watcher(stream))
        try:
            runpy.run_path(script,run_name='__main__')
        finally:
            sys.settrace(None)


def _watcher(stream):
    import bisect
    def snapshot(value):
        if isinstance(value,dict):
            return {str(k):snapshot(v) for k,v in value.items() if not callable(v)}
        if isinstance(value,(tuple,list,set)):
            return [snapshot(v) for v in value]
        if type(value).__module__=='numpy' and getattr(value,'ndim',None)==0:
            return value.item()
        if isinstance(value,(str,int,float,bool,type(None))):
            return value
        return type(value).__name__
    fields = ('ms now_ms elapsed r p risk_state strategy_state acct account amount amount_usdt '
              'entry_plan result positions cash tracker pname daykey is_shadow trade reason refusal why '
              'mid m context sub_ctx plan winner raw_amt amt candidates rr x a s pw be raw lim sz '
              'lo_s hi_s mul pa pk available_cash allowed workers settings side price levels budget '
              'shares fee_bps breakdown arrival fee details qty anchor seconds max_age_seconds '
              'window_seconds timestamp_ms target_ms start end i j bt action limit_price ask_p bid_p '
              'stamp_ms max_age_ms seconds_ago min_samples ek hour round_ns session_ns').split()
    watched = set(('load_config load_safety load_strategy_folder run_backtest ensure_round_cache '
                   'signal strategy_context build_account_context simulate_round book ref fee book_view spot_context statistical_features '
                   'levels top_of_book buy_fok sell_fok safety_order safety_update safety_shadow '
                   'load_profile _rollback_member_sent _e1_price_scaled_params _e1_night_hardened_post '
                   'decide _f _kelly _clamp_amount _fsp _decide_ae _decide_night').split()) | VIEW_FUNCS

    def watch(frame,event,arg):
        filename,name,line = frame.f_code.co_filename,frame.f_code.co_name,frame.f_lineno
        if not filename.startswith('/app/') or name=='<module>':
            return None
        account_line = filename.endswith(GUI) and 1214<=line<=1274
        consumer = event=='line' and ((name=='a4' and line==108) or
                                      (name in ('b1','b3','b4') and line==110))
        if event=='line' and not (consumer or account_line or name=='simulate_round' and 803<=line<=887
                or name in ('_f','_kelly','_clamp_amount','_fsp') or name=='decide' and line in (264,266,272,273)):
            return watch
        if name not in watched and name!='_bns' and not consumer and event!='exception' and not account_line:
            return watch
        loc = frame.f_locals
        data = {k:snapshot(loc[k]) for k in fields if k in loc and (k!='r' or isinstance(loc[k],dict))}
        if consumer and loc['pv']:
            data['bns_used'] = snapshot(loc['b'])
        if name=='_bns':
            state = loc['c']['state']['round']
            data.update(tag=loc['tag'],window_seconds=loc['w'],
                        cache=snapshot([state.get('_bk'),state.get('_bv')]))
        if name=='load_safety' and event=='return':
            data['builtin'] = frame.f_globals['SAFETY_MODULE'] is frame.f_globals['BUILTIN_SAFETY']
        if name=='run_backtest':
            data['config'] = snapshot(loc['c'])
        if name=='_rollback_member_sent':
            data['rollback'] = loc['member']['id']
        if name=='_fsp':
            state = loc['c']['state']['round']
            data['cache'] = [state.get('_fk'),state.get('_fv')]
        stack = []
        parent = frame.f_back
        simulation = loc if name=='simulate_round' else None
        while parent and parent.f_code.co_filename.startswith('/app/'):
            path = parent.f_code.co_filename
            pl = parent.f_locals
            if path==POOL_FILE and parent.f_lineno in (264,266,272):
                data['member'] = pl['m']['id']
            stack.append((Path(path).name,parent.f_code.co_name,parent.f_lineno))
            if parent.f_code.co_name in ('simulate_round','complete_round'):
                simulation = pl
                break
            parent = parent.f_back
        if simulation is not None:
            row = simulation['r']
            profile = simulation['p']['name'] if 'p' in simulation else 'coverage'
            data['key'] = [profile,row['id'],row['start'],simulation.get('ms')]
            data['market'] = row['market_id']
            history = simulation['h']
            if name=='_kelly' and 'member' in data:
                context = loc['c']
                data.update(native_account=simulation['acct'] is context['account'],
                            account=snapshot(context['account']),depth=context.get(loc['s']+'_ask_size'),
                            bps=context['fees'].rate_bps)
            if name=='decide':
                data['native_account'] = simulation.get('acct') is loc['context'].get('account')
            view = loc.get('self')
            if name in VIEW_FUNCS and type(view).__name__=='PriceSeriesView':
                data['view_ms'] = view.now_ms
                data['stream'] = ('reference' if view._times is history.ref_times else
                                  'spot' if view._times is history.spot_times else 'unknown')
                data['bounds'] = [view._segment_start,view._end]
                if event=='return':
                    i = view._end-1
                    if name in ('value_at_ms','_raw_value_at_ms'):
                        i = loc['i']
                    elif name=='at':
                        q = view.now_ms-loc['seconds_ago']*1000
                        i = bisect.bisect_right(view._times,q,view._segment_start,view._end)-1
                    if 'window_seconds' in loc:
                        start = bisect.bisect_left(view._times,view.now_ms-loc['window_seconds']*1000,
                                                   view._segment_start,view._end)
                        data['bounds'] = [start,view._end]
                    if name in ('has_continuous','continuous_seconds'):
                        i = view._segment_start
                    if (0 if name=='_raw_value_at_ms' else view._segment_start)<=i<view._end:
                        data['selected'] = [int(i),int(view._times[i]),float(view._prices[i])]
            if view is history and event=='call' and name in ('spot_context','statistical_features','book_view'):
                if name=='spot_context':
                    data['hit'] = (loc['ms'],loc['price']) in history._spot_ctx_cache
                elif name=='book_view':
                    data['hit'] = loc['ms'] in history._bv_cache
                else:
                    data['hit'] = loc['ms'] in history._stat_cache
            if view is history and event=='return' and name=='book_view':
                data['bounds'] = [arg._segment_start,arg._end]
            if event=='return' and view is history and name in ('book','ref','fee'):
                ms = loc['ms']
                if name=='fee':
                    source = history.fees.get(loc['mid'],[])
                    i = bisect.bisect_right(source,(ms,math.inf))-1
                    data['selected'] = [i,*source[i]] if i>=0 else None
                else:
                    i = bisect.bisect_right(history.times,ms)-1
                    data['sample_key'] = [int(i),int(history.times[i])] if i>=0 else None
                    data['selected'] = data['sample_key']
                    if name=='book':
                        i = bisect.bisect_right(history.booktimes,ms)-1
                        data['selected'] = [i,history.booktimes[i]] if i>=0 else None
                    data['reuse'] = line in (237,459)
        value = arg[0].__name__ if event=='exception' else snapshot(arg)
        stream.write(json.dumps([filename,name,line,event,stack,data,value],ensure_ascii=False)+'\n')
        return watch
    return watch


def _stamp(stream, data):
    # Return only raw source time; no substitution from a sample or reception.
    keys = {'book':('updateTimestampMs','timestamp'),
            'reference':('publishTime','publish_time','timestamp'),'spot':('T','E')}
    value = next((data[key] for key in keys[stream] if key in data),None)
    if value is None:
        return None
    if isinstance(value,str) and not value.isdecimal():
        return int(datetime.fromisoformat(value.replace('Z','+00:00')).timestamp()*1000)
    return int(float(value)*(1000 if float(value)<1e11 else 1))


def _settle(cash,cost,returned,shares,side,target,final,shadow):
    factor = .5 if final==target else float((final>target)==(side=='up'))
    total = returned+shares*factor
    pnl = total-cost
    return total,pnl,cash if shadow else cash+pnl


def _order(ask,bid,amount,cash,remaining,levels,bps):
    if not .46<=ask<=.86 or ask-bid>.035:
        return 'decision_quote',None
    if amount>cash:
        return 'insufficient_cash',None
    if remaining<=10000:
        return 'too_close_to_expiry',None
    limit = min(1,ask/.98)
    if levels and levels[0][0]<.46-.05-1e-9:
        return 'flash_crash_below_min_ask',None
    result = _fok(levels,amount,bps,True,limit)
    if result is not None:
        return 'fill',result
    if _fok(levels,amount,bps,True,1) is not None:
        return 'slippage_limit_cancelled',None
    return 'insufficient_buy_depth',None


def _defense(cli,case):
    import shutil
    case.assertEqual(cli._parse(ARGS[:1]+ARGS[-2:]+ARGS[1:-2]),(DB,DAY,OUT))
    for index,value in [(0,'paper'),(1,'--str'),(1,'--strategy=Q2.1'),(4,'external'),
                        (8,'2026-02-29'),(8,'20261201'),(8,'2026-1-01'),(10,'--fixture')]:
        changed = ARGS.copy()
        changed[index] = value
        with case.assertRaises(ValueError):
            cli._parse(changed)
    case.assertEqual(cli._paths(DB,OUT),(Path(DB),Path(OUT)))
    for db,out in [(DB,'relative'),('file:'+DB,OUT),(DB,'/reports/../local/new'),(DB,'/local/new')]:
        with case.assertRaisesRegex(ValueError,'overlapping paths' if out=='/local/new' else 'absolute canonical paths'):
            cli._paths(db,out)
    cli._load()
    app = Path('/temp/tree')
    shutil.copytree(APP,app)
    cli._verify_tree(app)
    (app/STRAT/'_原策略库/_kelly_sizing.py').write_bytes(b'')
    with case.assertRaisesRegex(ValueError,'blob'):
        cli._verify_tree(app)
    path = Path('/temp/input/TEST_FIXTURE.sqlite')
    path.parent.mkdir()
    failures = []
    end = D+86400
    late = f'update fee_history set recv_ms={end*1000-1} where market_id=288'
    extra = (f'insert into samples select {end},{end*1000+500},'+
             TABLES['samples'].split(',',2)[2]+' from samples where market_id=288')
    associations = []
    for field,valid in [('id',1),('outcomes[0].indexSet',1),('outcomes[1].indexSet',2)]:
        for value,reason in [(f"'{valid}'",None),(f'{valid}.0',None),
                             (f'{valid}.5','market id' if field=='id' else 'indexSet'),
                             ("json('true')",'market id' if field=='id' else 'indexSet')]:
            associations.append((f"update rounds set raw=json_set(raw,'$.markets[0].{field}',{value}) where market_id=1",reason))
    for mutation,reason in [('',None),*associations,(late,'fee_history unavailable'),
            ((late,extra),f'samples association {end}'),(extra,f'samples association {end}'),
            ('drop table samples','table samples'),
            ("update rounds set raw=replace(raw,'Down','下跌') where market_id=1",None),
            ("update rounds set raw=replace(raw,'Down','DOWN') where market_id=1",None),
            ("update rounds set raw=replace(raw,'Down','unknown') where market_id=1",'unknown direction'),
            ("update rounds set raw=json_set(raw,'$.markets[0].decimalPrecision','bad') where market_id=1",'decimalPrecision'),
            ("update rounds set raw=json_set(raw,'$.markets[0].speedBump',json('{\"delayMs\":\"bad\"}')) where market_id=1",'delayMs'),
            (f'update fee_history set recv_ms={D*1000+299999} where market_id=1','fee_history'),
            (f'update frames set recv_ms={D*1000-1501} where id=1','frames/prediction session'),
            (f'update frames set recv_ms={D*1000-1000} where id=1',None),
            (f'update samples set sample_ms={D*1000+600000} where market_id=2','samples association'),
            ('delete from samples where market_id=2','round .* missing'),
            ('update rounds set yes_name=\'Up\' where market_id=1','direction'),
            ('update frames set payload=zeroblob(3) where id=1','frames payload'),
            ('delete from fee_history where market_id=2','fee_history'),
            ('update stream_events set connected=0','prediction session'),
            ("update samples set reference_recv_ms=null where round_id='warm'",'reference left'),
            ("update samples set spot_event_ms=null where round_id='warm'",'spot left')]:
        _fixture(path,mutation)
        before = cli._identity(path)
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=20)) as con:
            con.row_factory = sqlite3.Row
            con.execute('BEGIN')
            try:
                if reason:
                    with case.assertRaisesRegex(ValueError,reason):
                        cli._inspect(con,DAY)
                else:
                    case.assertEqual(len(cli._inspect(con,DAY)),288)
            except (AssertionError,ValueError) as exc:
                failures.append((mutation,str(exc)))
        case.assertEqual(cli._identity(path),before)
        side = Path(str(path)+'-journal')
        side.touch()
        with case.assertRaisesRegex(ValueError,'sidecar'):
            cli._identity(path)
        side.unlink()
        path.unlink()
    case.assertFalse(failures,failures)
    print('DEFENSE OK')


def _stages(cli,gui,case):
    # Drive main's stage transitions only. Never call the replay engine here.
    import io
    from contextlib import redirect_stderr,redirect_stdout
    from unittest.mock import patch
    from tempfile import TemporaryDirectory
    for phase,reason,calls in [('race','OUTPUT FileExistsError',0),('register','ENGINE profile count',0),
                               ('throw','ENGINE RuntimeError',1),('missing','EVIDENCE missing',1)]:
        with TemporaryDirectory(dir='/temp') as parent:
            root = Path(parent)
            out = root/'new'
            config = root/'settings.json'
            if phase=='race':
                out.mkdir()
                (out/'keep').write_text('old')
            def partial(*args,**kwargs):
                folder = out/'20261201_000000_000000'
                folder.mkdir()
                (folder/'parameters.json').write_text('{}')
                if phase=='throw':
                    raise RuntimeError('component')
                return [],folder
            stderr,stdout = io.StringIO(),io.StringIO()
            register = gui.load_strategy_folder
            with (patch.object(cli,'_paths',return_value=(Path(DB),out)),
                  patch.object(cli,'_load',return_value=gui),
                  patch.object(cli,'_input',return_value=(_identity(Path(DB)),{})),
                  patch.object(gui,'CONFIG',config),
                  patch.object(gui,'load_strategy_folder',wraps=register) as registration,
                  patch.object(gui,'run_backtest',side_effect=partial) as engine,
                  redirect_stderr(stderr),redirect_stdout(stdout)):
                if phase=='register':
                    registration.return_value = []
                case.assertEqual(cli.main(ARGS),1)
            case.assertTrue(stderr.getvalue().startswith(reason),stderr.getvalue())
            case.assertEqual(len(stderr.getvalue().splitlines()),1)
            case.assertEqual(stdout.getvalue(),'')
            case.assertEqual(engine.call_count,calls)
            case.assertEqual(registration.call_count,int(phase!='race'))
            case.assertEqual(config.exists(),phase!='race')
            if phase=='race':
                case.assertEqual((out/'keep').read_text(),'old')
            elif phase=='register':
                case.assertEqual(list(out.iterdir()),[])
            else:
                case.assertEqual([p.name for p in out.rglob('*') if p.is_file()],['parameters.json'])
    print('STAGES OK')


def _amount_events(rows,verify,case):
    # Parser component: inject a B4 plan into a complete no-plan event envelope.
    source = MEMBER_FILES['B4.0']
    idx = max(i for i,r in enumerate(rows) if r[0]==source and r[1]=='decide' and r[3]=='return')
    key = rows[idx][5]['key']
    ctx = rows[idx][5]['context']
    plan = dict(side='up',amount=3.84,hold_to_settlement=True,reason='b4')
    member = dict(id='B4.0',weight=1.,min_stake=1.8,max_stake=3.5,depth_multiplier=1.2)
    final = dict(plan,amount=3.5,metadata=dict(pool_owner='B4.0',pool_agree=['B4.0'],
                                             pool_raw_amt=3.84,pool_final_amt=3.5))
    rows[idx][-1] = plan
    account = ctx['account']
    gross = 1./.6
    data = dict(key=key,member='B4.0',native_account=True,account=account,depth=8,bps=200,
                s='up',a=.6,pw=.99,lo_s=1.8,hi_s=4.5,mul=13.5,pa=.72,pk=.20,rr=None,
                be=1./(gross-.02*.4*gross/.6),raw=4.5,lim=[4.5,4.5,100,5,8*.6/1.25])
    file = Path(source).name
    stack = [[file,'b4',113],[file,'decide',119],*rows[idx][4]]
    calls = [[source,'_kelly',83,'call',stack,data,None],
             [source,'_f',19,'exception',[[file,'_kelly',89],*stack],dict(data,x=None),'TypeError'],
             [source,'_f',20,'return',[[file,'_kelly',89],*stack],dict(data,x=None),None]]
    calls.extend([source,'_kelly',line,'line',stack,data,None] for line in range(90,95))
    calls.append([source,'_kelly',94,'return',stack,data,3.84])
    calls = [row[:5]+[row[5].copy(),row[6]] for row in calls]
    rows[idx:idx] = calls
    pool = next(r for r in rows[idx:] if r[0]==POOL_FILE and r[1]=='decide' and r[3]=='return')
    pool[5]['candidates'] = [[member,plan,{},{}]]
    pool[-1] = final
    signal = next(r for r in rows[idx:] if r[1]=='signal' and r[3]=='return')
    signal[-1][0] = final
    consume = next(i for i in range(idx,len(rows)) if rows[i][1:4]==['simulate_round',822,'line'])
    rows[consume][5]['entry_plan'] = final
    landing = dict(rows[consume][5],ask_p=.6,bid_p=.58,amount=3.5)
    rows[consume+1:] = [['/app/'+GUI,'simulate_round',line,'line',[],landing,None] for line in (826,832,841)]
    case.assertEqual(verify(rows),2)
    for record,field,value,reason in [(calls[-1],-1,3.85,'member amount'),
                                      (calls[0][5],'native_account',False,'kelly account'),
                                      (calls[0][5],'account',{},'kelly account'),
                                      (calls[-1][5],'raw',4.4,'member caps'),
                                      (final['metadata'],'pool_owner','B3.0','pool metadata'),
                                      (final['metadata'],'pool_final_amt',3.51,'pool metadata'),
                                      (landing,'amount',3.51,'landing amount')]:
        original = record[field]
        record[field] = value
        with case.assertRaisesRegex(ValueError,reason):
            verify(rows)
        record[field] = original
    print('OBSERVATIONS OK')


def _bns_observations(gui,cfg,case):
    # Component only: flat reference above target, two valid A-session quotes.
    start = D+3*3600
    point = start*1000+135500
    fixture = Path('/temp/TEST_FIXTURE.A.sqlite')
    _fixture(fixture,'update samples set reference_price=50001',first_start=start)
    path = Path('/temp/TEST_FIXTURE.bns')
    with closing(sqlite3.connect(fixture.as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        row = dict(db.execute('select * from rounds where market_id=1').fetchone())
        history = gui.History(db,cfg)
        history.load_round(row)
        history.booktimes = [point]
        history.books = [(point,history.books[0][1])]
        with path.open('x') as stream:
            sys.settrace(_watcher(stream))
            try:
                result = gui.simulate_round(history,row,cfg['profiles'][0],cfg,100.)
            finally:
                sys.settrace(None)
        case.assertEqual(result['status'],'no_entry')
    uses = list(_uses(path))
    member = [u for u in uses if u.get('member')=='A4.0']
    case.assertEqual([u['q'] for u in member if u['function']=='points' and
                      u['stack'][0][1]=='_bns'],[point])
    case.assertEqual([u['q'] for u in member if u['function']=='change' and
                      u['stack'][0][1]=='a4'],[point,point+1000])
    buckets = [u for u in member if u['function']=='_bns']
    case.assertEqual([(u['q'],u['reuse']) for u in buckets],[(point,False),(point+1000,True)])
    for use in buckets:
        case.assertEqual(use['key'],[Q,row['id'],start,use['q']])
        case.assertEqual(use['ek'],['p',150,27])
        case.assertEqual(use['origin'],point)
        case.assertEqual(use['result']['sr'],.2)
    events = [json.loads(text) for text in path.read_text().splitlines()]
    first,hit = [i for i,r in enumerate(events) if r[1]=='_bns' and r[3]=='return']
    def reject(records,reason):
        path.write_text(''.join(json.dumps(r)+'\n' for r in records))
        with case.assertRaisesRegex(ValueError,reason):
            list(_uses(path))
    reject(events[:first]+events[first+1:],'bns origin consumption')
    sample, = [i for i,r in enumerate(events) if r[1]=='points' and r[3]=='return'
               and r[4][0][1]=='_bns']
    reject(events[:sample]+events[sample+1:],'bns origin write')
    hit_call = max(i for i,r in enumerate(events) if r[1]=='_bns' and r[3]=='call')
    reject(events[:hit_call]+events[hit+1:],'bns origin consumption')
    events[hit][-1]['sr'] = .21
    reject(events,'bns reuse')


def _shared(gui,cfg,case):
    _bns_observations(gui,cfg,case)
    # Component only: one sample before the tick; coverage cannot prime the tick.
    profiles = gui.load_strategy_folder(cfg['strategy_folder'],cfg)
    b3, = [p for p in profiles if p['name'].startswith('B3.0')]
    pool, = [p for p in profiles if p['name']==Q]
    point = D*1000+110500
    path = Path('/temp/TEST_FIXTURE.shared')
    comparisons = []
    with closing(sqlite3.connect(Path(DB).as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        row = dict(db.execute('select * from rounds where market_id=1').fetchone())
        for order in ([pool],[b3,pool]):
            history = gui.History(db,cfg)
            history.load_round(row)
            samples = [list(s) for s in history.by_round[row['id']]]
            next(s for s in samples if s[1]==point)[1] -= 1
            history.by_round = {row['id']:samples}
            history.booktimes = [point]
            history.books = [(point,history.books[0][1])]
            with path.open('w') as stream:
                sys.settrace(_watcher(stream))
                try:
                    gui.complete_round(history,row)
                    for profile in order:
                        case.assertEqual(gui.simulate_round(history,row,profile,cfg,100.)['status'],'no_entry')
                finally:
                    sys.settrace(None)
            uses = list(_uses(path))
            book, = [u for u in uses if u['function']=='book' and u['q']==point]
            case.assertEqual(book['origin'][0],order[0]['name'])
            case.assertEqual(book['reuse'],len(order)==2)
            facts = [dict(use=u,verdict='ok',evidence='TEST_FIXTURE') for u in uses]
            comparisons.append(_check_uses(path,facts))
    cold,warm = comparisons
    _compare(cold,warm,'shared.uses')
    dep = next(i for i,u in enumerate(uses) if u['function']=='value_at_ms' and u.get('via',[None])[0]==b3['name'])
    for field in ('q','result'):
        changed = warm.copy()
        use = warm[dep]['use'].copy()
        use[field] += 1
        changed[dep] = dict(warm[dep],use=use)
        with case.assertRaisesRegex(AssertionError,'use.'+field):
            _compare(cold,changed,'shared.uses')
    opposite = facts.copy()
    opposite[dep] = dict(facts[dep],verdict='excluded')
    with case.assertRaisesRegex(AssertionError,'verdict'):
        _compare(cold,_check_uses(path,opposite),'shared.uses')
    for name in ('statistical_features','spot_context'):
        case.assertTrue(any(u['function']==name and u['reuse'] and u['origin'][0]==b3['name'] for u in uses))
    events = [json.loads(text) for text in path.read_text().splitlines()]
    producer = next(i for i,r in enumerate(events) if r[1]=='statistical_features' and r[0]=='/app/'+GUI
                    and r[3]=='return' and r[5]['key'][0]==b3['name'])
    path.write_text(''.join(json.dumps(r)+'\n' for i,r in enumerate(events) if i!=producer))
    with case.assertRaisesRegex(ValueError,'origin'):
        list(_uses(path))
    print('OBSERVATIONS OK')


def _observations(gui,cfg,case):
    path = Path('/temp/TEST_FIXTURE.events')
    with closing(sqlite3.connect(Path(DB).as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        history = gui.History(db,cfg)
        row = dict(db.execute('select * from rounds where market_id=1').fetchone())
        history.load_round(row)
        # Two actual Q calls, no plan. Reposition only the component's book reception.
        history.booktimes = [D*1000+180500]
        history.books = [(history.booktimes[0],history.books[0][1])]
        with path.open('x') as stream:
            sys.settrace(_watcher(stream))
            try:
                gui.load_safety(cfg['strategy_folder'],cfg)
                gui.ensure_round_cache(Path(DB),[],cfg)
                case.assertTrue(gui.complete_round(history,row)['window_complete'])
                result = gui.simulate_round(history,row,cfg['profiles'][0],cfg,100.)
            finally:
                sys.settrace(None)
        case.assertEqual(result['status'],'no_entry')
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    def verify(records):
        path.write_text(''.join(json.dumps(r)+'\n' for r in records))
        return _check_calls(path)
    case.assertEqual(verify(rows),2)
    if sys.argv[1]=='amounts':
        return _amount_events(rows,verify,case)
    stop = max(i for i,r in enumerate(rows) if r[1:4]==['simulate_round',822,'line'])
    start = max(i for i in range(stop) if rows[i][1:4]==['simulate_round',818,'line'])
    case.assertEqual(rows[start][5]['key'],[Q,row['id'],D,D*1000+181500])
    case.assertEqual((rows[start-1][2],rows[stop+1][2]),(817,823))
    with case.assertRaisesRegex(ValueError,'missing decision book'):
        verify(rows[:start]+rows[stop+1:])
    start = max(i for i,r in enumerate(rows) if r[1]=='strategy_context' and r[3]=='return')
    stop = next(i for i in range(start,len(rows)) if rows[i][1:4]==['signal',730,'return'])
    with case.assertRaisesRegex(ValueError,'signal consumption'):
        verify(rows[:start]+rows[stop+1:])
    returns = [i for i,r in enumerate(rows) if r[1]=='decide' and r[3]=='return' and r[5].get('member')=='B4.0']
    case.assertEqual(len(returns),2)
    for bad in (rows[:returns[0]]+rows[returns[0]+1:], [r for r in rows if r[3]=='call'],
                [r for r in rows if not (r[5].get('member')=='B4.0' and r[5]['key'][-1]==D*1000+181500)],
                [r for r in rows if r[1]!='_e1_night_hardened_post']):
        with case.assertRaises(ValueError):
            verify(bad)
    changed = json.loads(json.dumps(rows))
    end = next(r for r in changed if r[0].endswith('_pool_engine.py') and r[1]=='decide' and r[3]=='return')
    end[5]['context']['state']['session']['_pool_member_errors'] = {'B4.0':1}
    with case.assertRaisesRegex(ValueError,'counter'):
        verify(changed)
    verify(rows)
    uses = list(_uses(path))
    anchors = [u for u in uses if u['function']=='value_at_ms']
    case.assertTrue(any(u['stream']=='reference' and u['q']==D*1000-180000 for u in anchors))
    case.assertTrue(any(u['function']=='book' and u['reuse'] and u['origin'][0]=='coverage' for u in uses))
    case.assertTrue(any(u['function']=='has_continuous' for u in uses))
    facts = [dict(use=u,verdict='ok',evidence='TEST_FIXTURE') for u in uses]
    _check_uses(path,facts)
    pos = next(i for i,u in enumerate(uses) if u['function']=='value_at_ms' and u['q']==D*1000-180000)
    case.assertEqual(uses[pos]['max_age_ms'],8000)
    wrong = facts.copy()
    wrong[pos] = dict(facts[pos],use=dict(uses[pos],q=uses[pos]['q']+1))
    for bad in (facts[:pos]+facts[pos+1:],wrong):
        with case.assertRaises((ValueError,AssertionError)):
            _check_uses(path,bad)
    print('OBSERVATIONS OK')


def _components():
    import importlib.util
    import inspect
    from unittest.mock import Mock
    case = unittest.TestCase()
    spec = importlib.util.spec_from_file_location('candidate',APP/CLI)
    if not spec or not spec.loader:
        raise ImportError(CLI)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    if sys.argv[1]=='defense':
        return _defense(cli,case)
    cli._verify_tree(APP)
    gui = cli._load()
    if sys.argv[1]=='stages':
        return _stages(cli,gui,case)
    cfg = cli._configure(gui,Path(DB),DAY,Path(OUT))
    if sys.argv[1]=='shared':
        return _shared(gui,cfg,case)
    if sys.argv[1] in ('observations','amounts'):
        return _observations(gui,cfg,case)
    case.assertEqual([p['name'] for p in cfg['profiles']],[Q])
    case.assertIs(gui.SAFETY_MODULE,gui.BUILTIN_SAFETY)
    case.assertEqual(gui.ensure_round_cache(Path(DB),[],cfg),(None,set(),{}))
    case.assertEqual(gui._backtest_workers(cfg,288),1)
    with closing(sqlite3.connect(Path(DB).as_uri()+'?mode=ro',uri=True,timeout=20)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        keys = cli._inspect(db,DAY)
        case.assertEqual(len(keys),288)
        with case.assertRaisesRegex(ValueError,'round'):
            cli._inspect(db,'2026-12-02')
        history = gui.History(db,cfg)
        row = dict(db.execute('select * from rounds where market_id=1').fetchone())
        history.load_round(row)
        coverage = gui.complete_round(history,row)
        case.assertEqual((coverage['imputed_seconds'],coverage['recorded_seconds'],coverage['window_complete'],coverage['strict_complete']),(2,298,True,False))
        case.assertEqual(history.book(D*1000+1500)[1],'ok')
        case.assertEqual(history.book(D*1000+1501)[1],'stale_book')
        book = history.book(D*1000+500)[0]
        for buy in (False,True):
            for side in ('up','down'):
                levels = _levels(book,False,side,buy,4)
                case.assertEqual(list(history.levels(book,side,buy)),levels)
        # Component: vary the sample phase only, observe native decision gate.
        original = history.by_round
        point = D*1000+110500
        sample = next(item for item in original[row['id']] if item[1]==point)
        queries = []
        def observe_book(frame,event,arg):
            if event=='call' and frame.f_code is gui.History.book.__code__:
                queries.append(frame.f_locals['ms'])
            return observe_book
        for phase,expected in [(-1,[point]),(0,[point]),(1,[])]:
            queries.clear()
            item = list(sample)
            item[1] = point+phase
            history.by_round = {row['id']:[item,item]}
            sys.settrace(observe_book)
            try:
                result = gui.simulate_round(history,row,cfg['profiles'][0],cfg,100)
            finally:
                sys.settrace(None)
                history.by_round = original
            case.assertEqual(queries,expected)
            case.assertEqual(result['status'],'no_entry')
        import backtest_history
        import numpy as np
        observations = np.array([(1000.,1000.,1000.,1.),(2000.,1000.,2000.,2.)],
                                dtype=[(key,'f8') for key in ('ms','event','recv','price')])
        def visible(rows):
            stamps,values,_,available = backtest_history._prices(rows,'price','event','recv')
            return gui.PriceSeriesView(stamps,values,1500,available_ms=available).current
        case.assertEqual(visible(observations[:1]),1.)
        case.assertIsNone(visible(observations))
        observations['price'][1] = 1.
        case.assertEqual(visible(observations),1.)
        for sample,frame,conn,why in [(1500,1500,1501,'ok'),(1501,1500,1501,'sample_or_connection_gap'),
                                      (1500,1501,1502,'stale_book'),(1500,1500,1500,'disconnected_or_stale_session')]:
            now = D*1000+10000
            history.times = [now-sample]
            history.timeline = [(D,now-sample,row['id'],50000,50000,now-sample,now-sample,1,0)]
            history.booktimes = [now-frame]
            history.books = [(now-frame,history.books[0][1])]
            history.conn_times = [now-conn]
            history.conn = [(now-conn,1)]
            history._book_res_cache.clear()
            case.assertEqual(history.book(now)[1],why)
        history.conn_times = [now-2000,now-900,now-500]
        history.conn = list(zip(history.conn_times,[1,0,1]))
        for point,why in [(now-901,'ok'),(now-900,'disconnected_or_stale_session'),
                          (now-500,'disconnected_or_stale_session'),(now-499,'ok')]:
            history.booktimes = [now-1500,now-499]
            history.books = [(t,history.books[0][1]) for t in history.booktimes]
            history._book_res_cache.clear()
            case.assertEqual(history.book(point)[1],why)
    for stream,span in [('reference',300000),('spot',120000)]:
        end = D*1000+110500
        left = end-span
        times = list(range(left,end+1,1000))
        for seq in (times,times[:-8],[left-5001,left+1]+times[1:],times[:1]+times[8:]):
            cli._prefix(stream,seq,end)
        for seq in ([left+1]+times[1:],times[10:],times[:-9]+[end-8001],
                    [left-8000,left+1]+times[1:],times[:1]+[left+8001]+times[9:]):
            with case.assertRaisesRegex(ValueError,stream):
                cli._prefix(stream,seq,end)
    for early in (5000,5001):
        stamps = [end-300000-early,end-299999]+list(range(end-299000,end+1,1000))
        view = gui.PriceSeriesView(stamps,list(range(len(stamps))),end)
        case.assertTrue(view.has_continuous(180))
        case.assertEqual(view.change(300) is None,early==5001)
    for age in (3000,3001,4000):
        view = gui.PriceSeriesView([end-age],[50000],end)
        case.assertEqual(view.at(0,3) is None,age>3000)
        case.assertEqual(view.change(3),0)
    signal = gui.STRATEGY_SIGNALS[Q]
    members = inspect.getclosurevars(signal).nonlocals['members']
    account = gui.build_account_context(100,0,0,cfg['_safety_limits'])
    ctx = dict(account=account,up_ask=.60,up_ask_size=8,params=cfg['profiles'][0],fees=gui.FeeView(200),
               data_quality={'ready':True},elapsed=180,remaining=120,round={'start':D},
               state={'round':{},'session':{},'continuous':{}},reference=50000,target=50000)
    case.assertIsNone(signal({'position':True}))
    case.assertEqual([m['id'] for m in members],['B4.0','B3.0','B1.0','A4.0','E1.0'])
    stamps = list(range(end-180000,end+1,1000))
    ctx.update(price=gui.PriceSeriesView(stamps,[50000]*len(stamps),end),
               spot=gui.PriceSeriesView(stamps,[50000]*len(stamps),end),fee_rate_bps=200,
               up_bid=.58,down_bid=.39,down_ask=.41,down_ask_size=8)
    called, errors = [],[]
    def watch_pool(frame,event,arg):
        if event=='exception' and '/有效策略/' in frame.f_code.co_filename:
            errors.append((frame.f_code.co_name,frame.f_lineno,arg[0].__name__))
        if frame.f_back.f_code is signal.__code__ and event=='call' and frame.f_code.co_name=='decide':
            called.append((frame.f_back.f_locals['m']['id'],Path(frame.f_code.co_filename).name))
        return watch_pool
    sys.settrace(watch_pool)
    try:
        case.assertIsNone(signal(ctx))
    finally:
        sys.settrace(None)
    case.assertEqual(errors,[])
    case.assertEqual([mid for mid,_ in called],[m['id'] for m in members])
    case.assertTrue(called[-1][1].startswith('B5.0'))
    case.assertNotIn('_pool_member_errors',ctx['state']['session'])
    # Direct native component only: same three-second bucket, then next bucket.
    import io
    stream = io.StringIO()
    fsp = members[0]['decide'].__globals__['_fsp']
    local_state = {'round':{}}
    sys.settrace(_watcher(stream))
    try:
        for elapsed in (180.5,181.5,183.5):
            case.assertEqual(fsp(dict(ctx,elapsed=elapsed,state=local_state)),50000.)
    finally:
        sys.settrace(None)
    events = [json.loads(text) for text in stream.getvalue().splitlines()]
    case.assertEqual([(r[2],r[5]['cache']) for r in events if r[1]=='_fsp' and r[3]=='return'],
                     [(40,[60,50000.]),(35,[60,50000.]),(40,[61,50000.])])
    e1 = members[-1]
    for hour,age in [(8,3000),(8,3001),(21,4000)]:
        spot_stamps = stamps[:-5]+[end-age]
        branch = dict(ctx,round={'start':D+hour*3600},params=e1['params'],
                      spot=gui.PriceSeriesView(spot_stamps,[50000]*len(spot_stamps),end),
                      state={'round':{},'session':{},'continuous':{}})
        lines = []
        def watch_branch(frame,event,arg):
            if event=='line' and frame.f_code.co_filename==MEMBER_FILES['E1.0']:
                lines.append(frame.f_lineno)
            return watch_branch
        sys.settrace(watch_branch)
        try:
            e1['decide'](branch)
        finally:
            sys.settrace(None)
        case.assertIn(351 if hour==8 else 352,lines)
        if hour==8:
            case.assertIn(80,lines)
            case.assertIn(83 if age==3000 else 81,lines)
        plan = {'side':'up'}
        post = e1['post_decide']
        case.assertEqual(post(branch,plan,{},{},hour),plan if hour==8 else None)
        if hour==21:
            case.assertEqual(branch['spot'].change(3),0.)
            case.assertEqual(post(dict(branch,target=49999),plan,{},{},hour),plan)
    for delta in (2000,2001):
        paired = [end-index*4000 for index in reversed(range(15))]
        spot = gui.PriceSeriesView(paired,[50001]*15,end)
        ref = gui.PriceSeriesView([t-delta for t in paired],[50000]*15,end)
        case.assertEqual(ref.fair_spot(spot),50000 if delta==2000 else None)
    late = gui.PriceSeriesView([end-2000,end-1000],[1,2],end,available_ms=[end-2000,end+1])
    case.assertEqual(late.current,1)
    tracker = {'peak_realized_pnl':0.}
    for n in range(4):
        gui.BUILTIN_SAFETY.update_risk_tracker(tracker,-1,end+n*300000,cfg['_safety_limits'])
    case.assertTrue(tracker['shadow_pause'])
    gui.BUILTIN_SAFETY.record_shadow_trade(tracker,1,cfg['_safety_limits'])
    case.assertFalse(tracker['shadow_pause'])
    case.assertEqual(tracker['total_realized_pnl'],-4)
    amount = None
    for member in members[:4]:
        events = []
        fn = member['decide'].__globals__['_kelly']
        def watch(frame,event,arg):
            if frame.f_code.co_filename==fn.__code__.co_filename:
                events.append((frame.f_code.co_name,event,frame.f_lineno,frame.f_back.f_lineno,
                               arg[0].__name__ if event=='exception' else None))
            return watch
        sys.settrace(watch)
        try:
            amount = fn(ctx,'up',.60,.99,1.8,4.5,13.5)
        finally:
            sys.settrace(None)
        case.assertEqual(amount,3.84)
        case.assertEqual([e for e in events if e[1]=='exception'],[('_f','exception',19,89,'TypeError')])
        case.assertTrue(any(e[:3]==('_f','return',20) for e in events))
        case.assertTrue(any(e[:3]==('_kelly','return',94) for e in events))
    case.assertIsNone(members[0]['decide'](ctx))
    case.assertEqual(members[-1]['params']['isolated_cores'],['B1.2_v13','v13'])
    for count,expected in [(1,3.5),(2,3.7)]:
        case.assertEqual(_pool_amount(members[0],amount,count,ctx,'up'),expected)
        case.assertEqual(signal.__globals__['_clamp_amount'](ctx,members[0],'up',amount,count,1.05,.78),expected)
    for buy,levels,limit in [(True,[(.6,1),(.61,10)],.61),(False,[(.6,1),(.59,10)],.59)]:
        native = gui.buy_fok if buy else gui.sell_fok
        select = gui.filter_buy_levels if buy else gui.filter_sell_levels
        for bound in (limit,limit+( -2e-12 if buy else 2e-12)):
            details = {}
            result = native(select(levels,bound),3,200,details)
            expected = _fok(levels,3,200,buy,bound)
            case.assertEqual((result,details.get('fees_usdt')),expected[:2] if expected else (None,None))
        case.assertIsNone(native(levels,100,200))
    case.assertEqual(gui.buy_limit_price(.6),.6/.98)
    case.assertEqual(gui.sell_limit_price(.6),.6*.98)
    case.assertEqual(gui.price_payout_factors(1,1),(.5,.5))
    case.assertEqual(gui.market_speed_bump_ms({'speedBump':{'delayMs':800,'liveFrom':'2026-11-30T16:00:00Z','liveDelayMs':1200}},D*1000),1200)
    # Late refusals are component observations, never native process codes.
    out = Path(OUT)
    out.mkdir()
    with case.assertRaises(FileExistsError):
        cli._reserve(out)
    fake = Mock()
    fake.run_backtest.side_effect = RuntimeError('engine')
    with case.assertRaisesRegex(RuntimeError,'engine'):
        cli._run(fake,cfg)
    with case.assertRaises(ValueError):
        cli._evidence(out,out,[],cfg,keys)
    case.assertEqual(json.loads(json.dumps(cfg)),cfg)
    # TEST_FIXTURE: one hand-computed evidence component, not a replay.
    folder = out/'20261201_000000_000000'
    folder.mkdir()
    (folder/'parameters.json').write_text(json.dumps(cfg))
    (folder/'traces').mkdir()
    start = '2026-12-01 00:00:00'
    rid = row['id']
    trade = dict(strategy=Q,round_id=rid,start=start,status='closed',reason='settlement',
                 entry_time='2026-12-01 00:00:01',exit_time='2026-12-01 00:05:00',side='up',
                 cost=3.,entry_ask=.6,entry_bid=.58,fees_usdt=.02*.4*5,
                 data_gap_reason='',data_gap_time='')
    net = 5-trade['fees_usdt']/.6
    trade.update(returned=net,pnl=net-3)
    summary = dict(strategy=Q,coverage_mode='window',uncertain_rounds=0,eligible_complete_rounds=1,
                   window_complete_rounds=1,strict_complete_rounds=0,closed_rounds=1,no_entry_rounds=0,
                   complete_profit_available=True,fees_usdt=trade['fees_usdt'],known_net_profit=trade['pnl'],
                   conservative_available_cash=100+trade['pnl'])
    trace = {str(D):[dict(event='buy',time=start,side='up',amount=3.,net_shares=net)]}
    trace_path = folder/'traces'/(Q.replace('.','')+'.json')
    trace_path.write_text(json.dumps(trace))
    for name,record in [('summary',summary),('round_coverage',coverage),('trades',trade)]:
        gui.write_csv(folder/(name+'.csv'),[record],list(record))
    with closing(sqlite3.connect(Path(DB).as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('BEGIN')
        records = dict(params=cfg,summary=[summary],trades=[trade],round_coverage=[coverage],trace=trace)
        _ledger(db,records)
        trade['fees_usdt'] *= 2
        with case.assertRaisesRegex(AssertionError,'fees_usdt'):
            _ledger(db,records)
    cli._evidence(out,folder,[summary],cfg,{rid:D})
    with case.assertRaisesRegex(ValueError,'round keys'):
        cli._evidence(out,folder,[summary],cfg,keys)
    trace_path.unlink()
    with case.assertRaisesRegex(ValueError,'missing traces'):
        cli._evidence(out,folder,[summary],cfg,{rid:D})
    case.assertTrue((folder/'summary.csv').is_file())
    print('COMPONENTS OK')


if __name__=='__main__':
    if sys.argv[1]=='trace':
        _observe(sys.argv[2],sys.argv[3:])
    if sys.argv[1]=='preflight':
        import tkinter, numpy, websocket
        _require((sys.version_info[:3],tkinter.TkVersion,numpy.__version__,websocket.__version__,sqlite3.sqlite_version)
                 ==((3,13,13),9.0,'2.5.0','1.9.2','3.50.4'),'dependencies')
        _readable(Path(sys.argv[2]),sys.argv[3])
        print('READABLE')
    elif sys.argv[1]=='ledger':
        report, = Path(OUT).iterdir()
        with closing(sqlite3.connect(Path(sys.argv[2]).as_uri()+'?mode=ro',uri=True,timeout=20)) as db:
            db.execute('BEGIN')
            _ledger(db,_projection(report,int(sys.argv[3])))
        print('LEDGER OK')
    elif sys.argv[1] in ('components','defense','observations','stages','shared','amounts'):
        _components()
