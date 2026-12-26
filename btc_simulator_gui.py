"""BTC五分钟图形回放软件。历史数据准备使用 NumPy，无需 API Key。
直接运行打开界面：python simulator.py
命令行：python simulator.py --headless --db "E:\\预测数据\\BTC五分钟_当前长期数据.sqlite"
离线合成测试：python simulator.py --selftest
"""
import argparse
import ast
import bisect
import copy
import csv
import html
import hashlib
import types
import json
import math
import multiprocessing
import operator
import os
import queue
import shutil
import sqlite3
import sys
import tempfile
import threading
import io
import zipfile
import zlib
import safety as BUILTIN_SAFETY
from execution_model import DATA_QUALITY_REVISION, usable_reference, round_quality_reason
from execution_model import (BOOK_MAX_AGE_MS, REFERENCE_EVENT_MAX_AGE_MS, REFERENCE_RECV_MAX_AGE_MS,
 STRATEGY_TICK_OFFSET_MS, DEFAULT_SLIPPAGE_BPS, PRE_CLOSE_BUY_GUARD_MS,
 buy_fok, sell_fok, buy_limit_price, sell_limit_price, filter_buy_levels, filter_sell_levels,
 market_speed_bump_ms, market_status_allows_trading, price_payout_factors)
from datetime import datetime, timezone, timedelta
from pathlib import Path
from strategy_runtime import (API_VERSION, CAPABILITIES, PriceSeriesView, RoundHistoryView,
 BookSeriesView, FeeView, normalize_entry_decision, normalize_exit_decision,
 statistical_features as gap_safe_statistical_features, data_quality, prepare_strategy_state,
 build_account_context, build_spot_context)
from backtest_history import Samples, RoundSamples, prepare_history, share_columns, attach_columns
from backtest_cache import (unpack_blob, extract_top_of_book, top_tuple_to_dict,
                            ensure_round_cache, open_cache_ro, load_cached_round, db_key_for,
                            aux_folder_signature, coverage_config_hash, build_round_tokens_and_prefixes,
                            strategy_run_key, load_cached_coverages, save_cached_coverages,
                            load_strategy_checkpoints, save_strategy_checkpoints)
from software_dashboard import PerformanceBoard
from calendar_views import PagedRows, week_start, chart_lines
from strategy_selector import StrategySelector

ROOT=Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parent
TZ=timezone(timedelta(hours=8))
USER_DIR=Path(os.environ.get('LOCALAPPDATA',str(Path.home()/'.local'/'share')))/'BTCReplay'
USER_DIR.mkdir(parents=True,exist_ok=True)


def default_data_root():
 return Path(r'E:\预测数据') if Path('E:\\').exists() else (USER_DIR/'data')


def _initial_dir_for(current_path='',remembered_dir='',is_file=False):
 if current_path:
  p=Path(current_path).expanduser()
  cand=p.parent if is_file else p
  if cand.is_dir():return str(cand)
 if remembered_dir:
  cand=Path(remembered_dir).expanduser()
  if cand.is_dir():return str(cand)
 return None


def _read_safety_policy_name(path):
 try:
  tree=ast.parse(path.read_text(encoding='utf-8-sig'),filename=str(path))
  for node in tree.body:
   if isinstance(node,ast.Assign):
    for target in node.targets:
     if isinstance(target,ast.Name) and target.id=='NAME' and isinstance(node.value,ast.Constant) and isinstance(node.value.value,str):
      text=node.value.value.strip()
      if text:return text
 except (OSError,SyntaxError,ValueError):
  pass
 return path.stem


def discover_safety_policies(folder=None):
 items=[]
 folder_txt=str(folder or '').strip()
 if folder_txt:
  root=Path(folder_txt).expanduser()
  if root.is_dir():
   for path in sorted(root.glob('*.py'),key=lambda p:p.name):
    if path.name.startswith('_'):continue
    items.append({'file':path.name,'path':str(path.resolve()),'name':_read_safety_policy_name(path)})
 if not items:
  items.append({'file':'','path':'','name':'内置默认 (safety.py)'})
 return items


CONFIG=USER_DIR/'settings.json'
MAX_IMPUTED_SAMPLE_SECONDS=2
STRATEGY_SIGNALS={}
STRATEGY_EXITS={}
STRATEGY_SIZERS={}
SAFETY_MODULE=None
DEFAULTS={
 'database':'','output':'',
 'strategy_folder':'','safety_folder':'','safety_policy_file':'','safety_policy_path':'',
 'last_data_dir':'','last_strategy_dir':'','last_safety_dir':'',
 'day':'','coverage_mode':'window','initial_cash':100.0,'latency_ms':1000,'signal_max_age_seconds':2,
 'fee_bps_override':None,'slippage_bps':BUILTIN_SAFETY.REAL_EXECUTION['slippage_bps'],'beijing_hours':[],
 'profiles':[
  dict(name='01_开局情绪顺势',mode='open_bias',stake=2.0,entry_start=0,entry_end=20,
       lookback=30,min_speed=0.2,min_impulse=5,min_distance=0,trend_lookback=300,
       max_entry_ask=.60,min_entry_ask=.05,max_spread=.06,tp=.2,exit_remaining=90,
       stop_loss=None,flip_multiple=0,flip_min_impulse=15),
  dict(name='02_开局错误换边',mode='open_bias',stake=2.0,entry_start=0,entry_end=20,
       lookback=30,min_speed=.2,min_impulse=5,min_distance=0,trend_lookback=300,
       max_entry_ask=.60,min_entry_ask=.05,max_spread=.06,tp=.2,exit_remaining=90,
       stop_loss=None,flip_multiple=1.0,flip_min_impulse=15),
  dict(name='03_前段冲高急跌反向',mode='reversal',stake=2.0,entry_start=20,entry_end=120,
       lookback=10,min_speed=1.0,min_impulse=15,min_distance=50,trend_lookback=300,
       max_entry_ask=.60,min_entry_ask=.05,max_spread=.06,tp=.2,exit_remaining=90,
       stop_loss=None,flip_multiple=0,flip_min_impulse=15),
  dict(name='04_前段反向加趋势过滤',mode='reversal_trend',stake=2.0,entry_start=20,entry_end=120,
       lookback=15,min_speed=1.0,min_impulse=20,min_distance=60,trend_lookback=300,
       max_entry_ask=.60,min_entry_ask=.05,max_spread=.06,tp=.2,exit_remaining=120,
       stop_loss=None,flip_multiple=0,flip_min_impulse=15),
  dict(name='05_前段顺势赚价差',mode='momentum',stake=2.0,entry_start=20,entry_end=120,
       lookback=10,min_speed=1.0,min_impulse=15,min_distance=50,trend_lookback=300,
       max_entry_ask=.85,min_entry_ask=.05,max_spread=.06,tp=.2,exit_remaining=60,
       stop_loss=None,flip_multiple=0,flip_min_impulse=15),
  dict(name='06_后段领先阈值等结算',mode='late_hold',stake=2.0,entry_start=240,entry_end=270,
       lookback=10,min_speed=0,min_impulse=0,min_distance=200,trend_lookback=300,
       max_entry_ask=.98,min_entry_ask=.05,max_spread=.04,tp=None,exit_remaining=0,
       stop_loss=None,flip_multiple=0,flip_min_impulse=15)
 ]}
HELP='''入场标准用三项同时筛选：距离=参考价-该时刻已知目标价；冲量=当前参考价-回看N秒参考价；速度=冲量/N（美元/秒）。反向：目标线上方且近期正冲量买跌，下方且负冲量买涨；趋势过滤版还要求过去trend_lookback秒趋势同向。顺势版买冲量方向。开局版参考开局前历史趋势，在报价接近均等时入场。所有模式默认每局只入场一次，换边版仅允许一次先买对家再卖原仓。止盈看整个仓位按买价bid全部卖出的手续费后净利润，默认0.2 USDT；不是每份上涨0.2。没有固定止损时填null，仍按剩余时间强制退出。后段版持有到结算，平局不擅自推断。
所有初始阈值只是待检验参数，不是盈利结论。历史参考价缺失时不拿现货补。历史盘口回放不保证实盘成交。
数据断点会切开连续指标；恢复后按各策略声明的回看时长重新预热，不完整五分钟局不进入主要收益。'''


def local(t):return datetime.fromtimestamp(t,TZ).strftime('%Y-%m-%d %H:%M:%S')
def unpack(v):return unpack_blob(v)
def sign(v):return 1 if v>0 else -1 if v<0 else 0

_INF=float('inf')
_REF_MISS=object()

class _CachedBook:
 __slots__=('idx','frame_id','_owner')
 def __init__(self,idx,frame_id,owner):
  self.idx=idx;self.frame_id=frame_id;self._owner=owner
 def _full(self):
  return self._owner._load_cached_full_book(self.idx,self.frame_id) or {}
 def __getitem__(self,key):
  return self._full()[key]
 def get(self,key,default=None):
  return self._full().get(key,default)

class _CachedBookRecords:
 __slots__=('_times',)
 def __init__(self,times):
  self._times=times
 def __len__(self):
  return len(self._times)
 def __getitem__(self,i):
  if isinstance(i,slice):
   indices=range(*i.indices(len(self._times)))
   return [(self._times[j],j) for j in indices]
  return (self._times[i],i)

def finite(v):
 try:return math.isfinite(float(v))
 except (ValueError,TypeError):return False


def validate(c):
 if not finite(c['initial_cash']) or c['initial_cash']<=0:raise ValueError('初始资金必须大于0')
 if not finite(c['latency_ms']) or not 0<=c['latency_ms']<=10000:raise ValueError('延迟须在0到10000毫秒之间')
 if c['fee_bps_override'] is not None and not 0<=c['fee_bps_override']<=1000:raise ValueError('手续费bps须为null或0到1000')
 if 'slippage_bps' in c and c['slippage_bps'] is not None and (not finite(c['slippage_bps']) or not 0<=c['slippage_bps']<=2000):raise ValueError('滑点bps须为0到2000')
 if c['beijing_hours'] and any(not isinstance(h,int) or not 0<=h<=23 for h in c['beijing_hours']):raise ValueError('时段须为0到23的整数数组')
 if c.get('coverage_mode','strict') not in ('strict','window'):raise ValueError('完整性模式错误')
 if not c['profiles']:raise ValueError('至少保留一个策略版本')
 names=set()
 for p in c['profiles']:
  if p['name'] in names:raise ValueError('策略名称不能重复')
  names.add(p['name'])
  if p['mode'] not in ('open_bias','reversal','reversal_trend','momentum','late_hold'):raise ValueError('未知mode')
  for k in ('stake','lookback','min_speed','min_impulse','min_distance','trend_lookback','max_spread','flip_multiple','flip_min_impulse'):
   if not finite(p[k]) or p[k]<0:raise ValueError(p['name']+' 参数错误 '+k)
  if p['stake']<=0 or p['lookback']<=0 or p['trend_lookback']<=0:raise ValueError('金额和回看秒数须大于0')
  if not 0<=p['entry_start']<=p['entry_end']<300:raise ValueError('入场秒数须在0到299')
  if not 0<=p['exit_remaining']<=300:raise ValueError('剩余退出秒数须为0到300')
  if p['mode']!='late_hold' and p['entry_end']>=300-p['exit_remaining']:raise ValueError('最晚入场须早于强制退出时间')
  if not 0<=p['min_entry_ask']<=p['max_entry_ask']<=1:raise ValueError('买入报价范围须在0到1')
  if p['tp'] is not None and (not finite(p['tp']) or p['tp']<=0):raise ValueError('止盈须大于0或null')
  if p['stop_loss'] is not None and (not finite(p['stop_loss']) or p['stop_loss']<=0):raise ValueError('止损填正数或null')
  for key in ('continuous_lookback_seconds','history_lookback_seconds'):
   if key in p and (not finite(p[key]) or p[key]<0):raise ValueError(p['name']+' 参数错误 '+key)
  if 'min_clean_rounds' in p and (not isinstance(p['min_clean_rounds'],int) or p['min_clean_rounds']<0):raise ValueError(p['name']+' min_clean_rounds须为非负整数')


_S_TS,_S_MS,_S_RID,_S_TGT,_S_REF,_S_REV,_S_RRCV,_S_BC,_S_IMP=0,1,2,3,4,5,6,7,8


class History:
 def __init__(self,db,c,prepared=None,cache_db=None,cache_db_key=None,cached_round_ids=None):
  self.db,self.c=db,c
  self.signals,self.exits,self.sizers=STRATEGY_SIGNALS,STRATEGY_EXITS,STRATEGY_SIZERS
  self._cache_db=cache_db
  self._cache_db_key=cache_db_key
  self._cached_round_ids=set(cached_round_ids) if cached_round_ids else set()
  self._cached_round=None
  if prepared is None:
   prepared=prepare_history(db,c,MAX_IMPUTED_SAMPLE_SECONDS,lambda:None,lambda msg:None)
  columns,meta=prepared
  self.timeline=Samples(columns['samples'],meta['ids'],meta['spans'])
  self.by_round=RoundSamples(self.timeline)
  self.times=columns['times']
  self.ref_times,self.ref_values,self._ref_seg_starts=columns['ref_times'],columns['ref_values'],columns['_ref_seg_starts']
  self.spot_times,self.spot_values,self._spot_seg_starts=columns['spot_times'],columns['spot_values'],columns['_spot_seg_starts']
  self.ref_available_ms=columns.get('ref_available_ms')
  self.spot_available_ms=columns.get('spot_available_ms')
  self.speed_bump_ms=0
  self.conn=meta['conn']
  self.conn_times=[r[0] for r in self.conn]
  self._stat_cache={};self._round_history_cache={};self._ref_cache={}
  self._pv_cache={};self._sv_cache={};self._rv_cache={};self._bv_cache={}
  self._spot_ctx_cache={};self._book_res_cache={};self._mkt_feat_cache={};self._book_levels_cache={};self._round_at_elapsed_cache={};self._blob_data_cache={}
  self._ofi_prefix=None
  self.metadata={}
  self.fees={}

 def ref(self,ms):
  cached=self._ref_cache.get(ms,_REF_MISS)
  if cached is not _REF_MISS:return cached
  if not usable_reference(ms):self._ref_cache[ms]=None;return None
  i=bisect.bisect_right(self.times,ms)-1
  if i<0:self._ref_cache[ms]=None;return None
  r=self.timeline[i];age=self.c['signal_max_age_seconds']*1000
  if ms-r[_S_MS]>age or r[_S_REF] is None:self._ref_cache[ms]=None;return None
  event=r[_S_REV];received=r[_S_RRCV]
  ref_recv_limit=max(float(age),float(REFERENCE_RECV_MAX_AGE_MS))
  if not usable_reference(event) or received is None or received>ms or ms-received>ref_recv_limit or not 0<=ms-event<=REFERENCE_EVENT_MAX_AGE_MS:self._ref_cache[ms]=None;return None
  val=r[_S_REF];self._ref_cache[ms]=val
  return val

 def statistical_features(self,ms,current=None):
  """Gap-safe causal features shared with the live simulator."""
  cached=self._stat_cache.get(ms)
  if cached is not None:return dict(cached,returns=dict(cached['returns']))
  result=gap_safe_statistical_features(self.price_view(ms))
  self._stat_cache[ms]=result
  return dict(result,returns=dict(result['returns']))

 def recent_round_stability(self,current_start,elapsed,lookback_seconds):
  """Prior completed five-minute rounds at the same elapsed second; causal only."""
  key=(current_start,elapsed,lookback_seconds);cached=self._round_history_cache.get(key)
  if cached is not None:return [dict(row) for row in cached]
  result=[];start=int(current_start)//300*300-300;oldest=current_start-lookback_seconds
  while start>=oldest:
   target=self.ref(start*1000);probe=self.ref((start+elapsed)*1000);final=self.ref((start+300)*1000)
   if target is not None and probe is not None and final is not None and probe!=target and final!=target:
    lead=1 if probe>target else -1;winner=1 if final>target else -1
    result.append(dict(distance=probe-target,lead=lead,stable=lead==winner))
   start-=300
  self._round_history_cache[key]=result
  return [dict(row) for row in result]

 def fee(self,mid,ms):
  if self.c['fee_bps_override'] is not None:return self.c['fee_bps_override']
  xs=self.fees.get(mid)
  if xs is None:
   row=self.db.execute('SELECT recv_ms,fee_bps FROM fee_history WHERE market_id=? AND recv_ms<=? ORDER BY recv_ms DESC,id DESC LIMIT 1',(mid,ms)).fetchone()
   return row[1] if row else None
  i=bisect.bisect_right(xs,(ms,float('inf')))-1
  return xs[i][1] if i>=0 else None

 def load_round(self,r):
  self._stat_cache.clear();self._round_history_cache.clear();self._ref_cache.clear()
  self._pv_cache.clear();self._sv_cache.clear();self._rv_cache.clear();self._bv_cache.clear()
  self._spot_ctx_cache.clear();self._book_res_cache.clear();self._mkt_feat_cache.clear();self._book_levels_cache.clear();self._round_at_elapsed_cache.clear();self._blob_data_cache.clear()
  self._ofi_prefix=None
  self._cached_round=None
  self.fees.clear()
  self.precision=r['_precision'] if '_precision' in r else _market_precision(r);self.yes_up=r['yes_name'].lower() in ('up','涨','上涨')
  if r['yes_name'].lower() not in ('up','down','涨','跌','上涨','下跌'):raise ValueError('无法映射涨跌结果')
  self.speed_bump_ms=int(r['_speed_bump_ms']) if '_speed_bump_ms' in r else _market_speed_bump_ms(r)
  self.current=r
  mid=int(r['market_id']);start,end=r['start']*1000,r['end']*1000
  self.books=[];self._book_cache={};self._book_feature_cache={}
  if self._cache_db is not None and r['id'] in self._cached_round_ids:
   cr=load_cached_round(self._cache_db,self._cache_db_key,r)
   if cr is not None:
    self._cached_round=cr
    self.booktimes=cr.book_times
    self.books=_CachedBookRecords(cr.book_times)
    self._ofi_prefix=cr.ofi_prefix
    self.statuses=cr.statuses
    self.fees[mid]=cr.fees
    return
  ob_topic='predictOrderbook/'+str(mid);ts_topic='predictTradingStatus/'+str(mid);ms_topic='predictMarketStatus/'+str(mid)
  before=self.db.execute('SELECT recv_ms,payload FROM frames WHERE topic=? AND market_id=? AND recv_ms<? ORDER BY recv_ms DESC,id DESC LIMIT 1',(ob_topic,mid,start)).fetchone()
  if before:self.books.append((before[0],before[1]))
  ts_rows=list(self.db.execute('SELECT recv_ms,payload FROM frames WHERE topic=? AND market_id=? AND recv_ms<? ORDER BY recv_ms DESC,id DESC LIMIT 1',(ts_topic,mid,start)))
  ms_rows=list(self.db.execute('SELECT recv_ms,payload FROM frames WHERE topic=? AND market_id=? AND recv_ms<? ORDER BY recv_ms DESC,id DESC LIMIT 1',(ms_topic,mid,start)))
  for t,topic,blob in self.db.execute('SELECT recv_ms,topic,payload FROM frames WHERE market_id=? AND recv_ms>=? AND recv_ms<? ORDER BY recv_ms,id',(mid,start,end)):
   if topic==ob_topic:self.books.append((t,blob))
   elif topic==ts_topic:ts_rows.append((t,blob))
   elif topic==ms_topic:ms_rows.append((t,blob))
  self.booktimes=[x[0] for x in self.books]
  f_before=self.db.execute('SELECT recv_ms,fee_bps FROM fee_history WHERE market_id=? AND recv_ms<? ORDER BY recv_ms DESC,id DESC LIMIT 1',(mid,start)).fetchone()
  f_rows=([f_before] if f_before else [])+list(self.db.execute('SELECT recv_ms,fee_bps FROM fee_history WHERE market_id=? AND recv_ms>=? AND recv_ms<? ORDER BY recv_ms,id',(mid,start,end)))
  self.fees[mid]=[(row[0],row[1]) for row in f_rows]
  self.statuses=[]
  for rows in (ts_rows,ms_rows):
   events=[]
   for t,blob in rows:
    d=unpack(blob).get('data');v=d.get('tradingStatus',d.get('status')) if isinstance(d,dict) else d
    if v:events.append((t,str(v).upper()))
   events.sort();self.statuses.append(events)

 def price_view(self,ms):
  pv=self._pv_cache.get(ms)
  if pv is None:
   pv=PriceSeriesView(self.ref_times,self.ref_values,ms,segment_starts=self._ref_seg_starts,available_ms=self.ref_available_ms)
   self._pv_cache[ms]=pv
  return pv

 def spot_view(self,ms):
  sv=self._sv_cache.get(ms)
  if sv is None:
   sv=PriceSeriesView(self.spot_times,self.spot_values,ms,segment_starts=self._spot_seg_starts,available_ms=self.spot_available_ms)
   self._sv_cache[ms]=sv
  return sv

 def round_view(self,ms):
  rv=self._rv_cache.get(ms)
  if rv is None:
   rv=RoundHistoryView(self.price_view(ms),self.current['start'],cache=self._round_at_elapsed_cache)
   self._rv_cache[ms]=rv
  return rv

 def _ensure_ofi_prefix(self):
  if self._ofi_prefix is not None:return self._ofi_prefix
  pos=[];up_v=[];up_d=[];dn_v=[];dn_d=[]
  uv=ud=dv=dd=0.0
  prev=None
  for idx,(_,blob) in enumerate(self.books):
   feat=self.book_payload_features(blob)
   if feat is None:continue
   pos.append(idx)
   if prev is not None:
    b0=prev['up_bid'];b1=feat['up_bid'];a0=prev['up_ask'];a1=feat['up_ask']
    if b0 is not None and b1 is not None and a0 is not None and a1 is not None:
     qb0=prev['up_bid_size'] or 0.0;qb1=feat['up_bid_size'] or 0.0
     qa0=prev['up_ask_size'] or 0.0;qa1=feat['up_ask_size'] or 0.0
     uv+=(qb1 if b1>=b0 else 0.0)-(qb0 if b1<=b0 else 0.0)
     uv-=(qa1 if a1<=a0 else 0.0)-(qa0 if a1>=a0 else 0.0)
     ud+=(qb0+qb1+qa0+qa1)*0.25
    b0=prev['down_bid'];b1=feat['down_bid'];a0=prev['down_ask'];a1=feat['down_ask']
    if b0 is not None and b1 is not None and a0 is not None and a1 is not None:
     qb0=prev['down_bid_size'] or 0.0;qb1=feat['down_bid_size'] or 0.0
     qa0=prev['down_ask_size'] or 0.0;qa1=feat['down_ask_size'] or 0.0
     dv+=(qb1 if b1>=b0 else 0.0)-(qb0 if b1<=b0 else 0.0)
     dv-=(qa1 if a1<=a0 else 0.0)-(qa0 if a1>=a0 else 0.0)
     dd+=(qb0+qb1+qa0+qa1)*0.25
   up_v.append(uv);up_d.append(ud);dn_v.append(dv);dn_d.append(dd)
   prev=feat
  self._ofi_prefix=(pos,up_v,up_d,dn_v,dn_d)
  return self._ofi_prefix

 def _ofi_lookup(self,side,start,end,normalized):
  pos,up_v,up_d,dn_v,dn_d=self._ensure_ofi_prefix()
  lo=bisect.bisect_left(pos,start);hi=bisect.bisect_left(pos,end)
  if hi-lo<2:return 0.0
  if side=='up':
   val=up_v[hi-1]-up_v[lo];dep=up_d[hi-1]-up_d[lo]
  elif side=='down':
   val=dn_v[hi-1]-dn_v[lo];dep=dn_d[hi-1]-dn_d[lo]
  else:
   return 0.0
  return val/dep if normalized and dep>0 else val

 def book_view(self,ms):
  bv=self._bv_cache.get(ms)
  if bv is None:
   bv=BookSeriesView(self.books,ms,self.book_payload_features,self.booktimes,self.price_view(ms).segment_id,ofi_provider=self._ofi_lookup)
   self._bv_cache[ms]=bv
  return bv

 def spot_context(self,ms,price):
  key=(ms,price)
  ctx=self._spot_ctx_cache.get(key)
  if ctx is None:
   ctx=build_spot_context(self.spot_view(ms),price)
   self._spot_ctx_cache[key]=ctx
  return ctx

 def _decode_blob(self,blob):
  key=id(blob)
  if key not in self._blob_data_cache:
   data=unpack(blob).get('data')
   self._blob_data_cache[key]=data if isinstance(data,dict) else None
  return self._blob_data_cache[key]

 def _load_cached_full_book(self,idx,frame_id):
  if idx not in self._book_cache:
   row=self.db.execute('SELECT payload FROM frames WHERE id=?',(frame_id,)).fetchone()
   if row and row[0] is not None:
    data=unpack(row[0]).get('data')
    self._book_cache[idx]=data if isinstance(data,dict) else None
   else:
    self._book_cache[idx]=None
  return self._book_cache[idx]

 def book_data(self,index):
  cr=self._cached_round
  if cr is not None:
   if index<0 or index>=len(cr.valid_mask) or not cr.valid_mask[index]:return None
   return self._load_cached_full_book(index,int(cr.book_frame_ids[index]))
  if index not in self._book_cache:
   self._book_cache[index]=self._decode_blob(self.books[index][1])
  return self._book_cache[index]

 def book_payload_features(self,blob):
  cr=self._cached_round
  if cr is not None and type(blob) is int:
   if blob not in self._book_feature_cache:
    self._book_feature_cache[blob]=cr.feature_dict(blob)
   return self._book_feature_cache[blob]
  key=id(blob)
  if key not in self._book_feature_cache:
   data=self._decode_blob(blob)
   self._book_feature_cache[key]=self.market_features_for(data) if data is not None else None
  return self._book_feature_cache[key]

 def market_features_for(self,b):
  if b is None:return {}
  if isinstance(b,_CachedBook):
   return self.book_payload_features(b.idx) or {}
  key=id(b)
  res=self._mkt_feat_cache.get(key)
  if res is None:
   res=market_features(self,b)
   self._mkt_feat_cache[key]=res
  return res

 def top_of_book(self,b,side,is_buy):
  if isinstance(b,_CachedBook):
   return self._cached_round.top_side(b.idx,side,is_buy)
  feat=self.market_features_for(b)
  suffix='ask' if is_buy else 'bid'
  return feat.get(side+'_'+suffix),feat.get(side+'_'+suffix+'_size')

 def book(self,ms):
  cached=self._book_res_cache.get(ms)
  if cached is not None:return cached
  r=self.current
  if not r['start']*1000<=ms<r['end']*1000:
   res=(None,'outside_round')
  else:
   # There must be a contemporaneous sampler row: no trading beyond recording end.
   i=bisect.bisect_right(self.times,ms)-1
   if i<0:
    res=(None,'missing_sample')
   else:
    sample=self.timeline[i]
    if ms-sample[_S_MS]>1500 or sample[_S_RID]!=r['id'] or not sample[_S_BC]:
     res=(None,'sample_or_connection_gap')
    else:
     i=bisect.bisect_right(self.booktimes,ms)-1
     cr=self._cached_round
     if cr is not None:
      vm=cr.valid_mask
      while i>=0 and not vm[i]:i-=1
      if i<0:
       res=(None,'missing_book')
      else:
       bt=self.booktimes[i]
       if ms-bt>BOOK_MAX_AGE_MS:
        res=(None,'stale_book')
       else:
        j=bisect.bisect_right(self.conn_times,ms)-1
        if j<0 or not self.conn[j][1] or self.conn[j][0]>=bt:
         res=(None,'disconnected_or_stale_session')
        else:
         blocked=False
         for events in self.statuses:
          k=bisect.bisect_right(events,(ms,chr(0x10ffff)))-1
          if k>=0 and not market_status_allows_trading(events[k][1]):
           blocked=True;break
         res=(None,'market_not_open') if blocked else (_CachedBook(i,int(cr.book_frame_ids[i]),self),'ok')
     else:
      while i>=0 and self.book_data(i) is None:i-=1
      if i<0:
       res=(None,'missing_book')
      else:
       bt=self.books[i][0];b=self.book_data(i)
       # Match the live paper engine: a connected websocket is not enough when the
       # most recent order book itself has stopped updating.
       if ms-bt>BOOK_MAX_AGE_MS:
        res=(None,'stale_book')
       else:
        j=bisect.bisect_right(self.conn_times,ms)-1
        if j<0 or not self.conn[j][1] or self.conn[j][0]>=bt:
         res=(None,'disconnected_or_stale_session')
        else:
         blocked=False
         for events in self.statuses:
          k=bisect.bisect_right(events,(ms,chr(0x10ffff)))-1
          if k>=0 and not market_status_allows_trading(events[k][1]):
           blocked=True;break
         res=(None,'market_not_open') if blocked else (b,'ok')
  self._book_res_cache[ms]=res
  return res

 def levels(self,b,side,buy):
  is_cached=isinstance(b,_CachedBook)
  key=(('c',b.idx) if is_cached else id(b),side,buy)
  cached=self._book_levels_cache.get(key)
  if cached is not None:return cached
  raw_book=self._load_cached_full_book(b.idx,b.frame_id) if is_cached else b
  if not raw_book:
   self._book_levels_cache[key]=();return ()
  yes=(side=='up')==self.yes_up;bkey='asks' if yes==buy else 'bids';out=[];prec=self.precision;_inf=_INF
  for x in raw_book.get(bkey,[]):
   if len(x)<2:continue
   p=x[0];q=x[1]
   if (type(p) is float or type(p) is int) and (type(q) is float or type(q) is int):
    pf=float(p);qf=float(q)
   else:
    if isinstance(p,bool) or isinstance(q,bool):continue
    try:pf=float(p);qf=float(q)
    except (TypeError,ValueError):continue
   if not (-_inf<pf<_inf and 0.0<qf<_inf):continue
   pf=pf if yes else round(1-pf,prec)
   if 0<pf<=1 and qf>0:out.append((pf,qf))
  res=tuple(sorted(out,reverse=not buy,key=operator.itemgetter(0)))
  self._book_levels_cache[key]=res
  return res


def buy(levels,budget,fee,breakdown=None):
 return buy_fok(levels,budget,fee,breakdown)


def sell(levels,shares,fee,breakdown=None):
 return sell_fok(levels,shares,fee,breakdown)




def _validate_safety_settings_and_limits(values,limits,module=None):
 for key in ('initial_cash','latency_ms','signal_max_age_seconds','fee_bps_override'):
  if key not in values:raise ValueError('safety.py SETTINGS缺少 '+key)
 if not finite(values['initial_cash']) or values['initial_cash']<=0:raise ValueError('安全文件初始资金必须大于0')
 if not finite(values['latency_ms']) or not 0<=values['latency_ms']<=10000:raise ValueError('安全文件延迟须为0到10000毫秒')
 if not finite(values['signal_max_age_seconds']) or values['signal_max_age_seconds']<=0:raise ValueError('安全文件信号有效秒数须大于0')
 fee=values['fee_bps_override']
 if fee is not None and (not finite(fee) or not 0<=fee<=1000):raise ValueError('安全文件费率bps须为null/None或0到1000')
 slip=values.get('slippage_bps',getattr(module,'REAL_EXECUTION',{}).get('slippage_bps',DEFAULT_SLIPPAGE_BPS) if module is not None else DEFAULT_SLIPPAGE_BPS)
 if not finite(slip) or not 0<=slip<=2000:raise ValueError('安全文件滑点bps须为0到2000')
 for key,value in limits.items():
  if key in ('allow_flip','allow_reentry','unbounded_cash'):
   if not isinstance(value,bool):raise ValueError(key+'必须为True/False')
  elif value is not None and (not finite(value) or value<=0):raise ValueError('风险限额须为正数或None：'+key)
 return int(slip)


def load_safety(folder,settings,safety_file=None,frozen_safety_source=None):
 global SAFETY_MODULE
 target_path=None
 if safety_file:
  target_path=Path(safety_file).expanduser()
 elif frozen_safety_source is None:
  saved_path=settings.get('safety_policy_path','')
  saved_file=settings.get('safety_policy_file','')
  if saved_path and Path(saved_path).expanduser().is_file():
   target_path=Path(saved_path).expanduser()
  elif saved_file:
   safety_root=str(settings.get('safety_folder') or '').strip()
   if safety_root:
    cand=Path(safety_root).expanduser()/saved_file
    if cand.is_file():target_path=cand
 if target_path is not None and frozen_safety_source is None and not target_path.is_file():
  raise ValueError('找不到安全策略文件：'+str(target_path))
 if target_path is not None or frozen_safety_source is not None:
  label_path=str(target_path) if target_path is not None else str(settings.get('_safety_file') or 'frozen_safety.py')
  source=frozen_safety_source if frozen_safety_source is not None else target_path.read_text(encoding='utf-8-sig')
  src_sha=hashlib.sha256(source.encode('utf-8')).hexdigest()
  stem=Path(label_path).stem or 'custom'
  module=types.ModuleType('btc_safety_'+stem)
  module.__file__=label_path
  exec(compile(source,label_path,'exec'),module.__dict__)
  values=dict(BUILTIN_SAFETY.PAPER_SETTINGS)
  if getattr(module,'SETTINGS',None):
   values.update(module.SETTINGS)
  limits=dict(BUILTIN_SAFETY.DEFAULT_POLICY_LIMITS)
  if getattr(module,'LIMITS',None):
   limits.update(module.LIMITS)
  slip=_validate_safety_settings_and_limits(values,limits,module)
  module.SETTINGS=values
  module.LIMITS=limits
  if not callable(getattr(module,'check_order',None)):
   module.check_order=lambda ctx,_l=limits,_ic=values['initial_cash']:BUILTIN_SAFETY._check(ctx,_l,_ic)
  if not callable(getattr(module,'force_exit',None)):
   module.force_exit=lambda ctx,_l=limits:BUILTIN_SAFETY._exit(ctx,_l)
  if not callable(getattr(module,'update_risk_tracker',None)):
   module.update_risk_tracker=BUILTIN_SAFETY.update_risk_tracker
  if not callable(getattr(module,'record_shadow_trade',None)):
   module.record_shadow_trade=BUILTIN_SAFETY.record_shadow_trade
  settings.update({k:values[k] for k in ('initial_cash','latency_ms','signal_max_age_seconds','fee_bps_override')})
  settings['slippage_bps']=slip
  fingerprint=json.dumps({'settings':values,'limits':limits,'slippage_bps':slip,'source_sha256':src_sha},ensure_ascii=False,sort_keys=True,separators=(',',':'))
  settings['_safety_file']=label_path
  settings['_safety_name']=str(getattr(module,'NAME','') or stem).strip() or stem
  settings['_safety_source_sha256']=src_sha
  settings['_safety_sha256']=hashlib.sha256(fingerprint.encode()).hexdigest()
  settings['_safety_limits']=copy.deepcopy(limits)
  SAFETY_MODULE=module
  return
 module=BUILTIN_SAFETY
 values=module.SETTINGS
 limits=module.LIMITS
 slip=_validate_safety_settings_and_limits(values,limits,module)
 if not callable(getattr(module,'check_order',None)) or not callable(getattr(module,'force_exit',None)):raise ValueError('安全文件须定义check_order与force_exit')
 settings.update({k:values[k] for k in ('initial_cash','latency_ms','signal_max_age_seconds','fee_bps_override')})
 settings['slippage_bps']=slip
 fingerprint=json.dumps({'settings':values,'limits':limits,'slippage_bps':slip},ensure_ascii=False,sort_keys=True,separators=(',',':'))
 settings['_safety_file']='EXE内置 safety.py'
 settings['_safety_name']='内置默认 (safety.py)'
 settings.pop('_safety_source_sha256',None)
 settings['_safety_sha256']=hashlib.sha256(fingerprint.encode()).hexdigest()
 settings['_safety_limits']=copy.deepcopy(limits)
 SAFETY_MODULE=module


def safety_order(c,risk_state,amount,cash,spent,action,now_ms=None):
 if SAFETY_MODULE is None or not c.get('_safety_sha256'):return None
 rs=risk_state or {}
 answer=SAFETY_MODULE.check_order(dict(amount=amount,available_cash=cash,round_gross_spent=spent,action=action,
      daily_realized_pnl=rs.get('daily_realized_pnl',0),total_realized_pnl=rs.get('total_realized_pnl',0),
      peak_drawdown=rs.get('current_drawdown',rs.get('peak_drawdown',0.0)),
      peak_drawdown_halted=bool(rs.get('peak_drawdown_halted',False)),
      shadow_pause=bool(rs.get('shadow_pause',False)),
      is_shadow=bool(rs.get('is_shadow',False)),
      cooldown_until_ms=rs.get('cooldown_until_ms'),now_ms=now_ms))
 if answer is not None and not isinstance(answer,str):raise ValueError('safety.check_order须返回原因字符串或None')
 return answer


def safety_exit(c,pnl):
 if SAFETY_MODULE is None or not c.get('_safety_sha256'):return None
 answer=SAFETY_MODULE.force_exit(dict(net_profit=pnl))
 if answer is not None and not isinstance(answer,str):raise ValueError('safety.force_exit须返回原因字符串或None')
 return answer


def load_strategy_folder(folder,settings,source_files=None,frozen_sources=None):
 folder=Path(folder).expanduser().resolve()
 if frozen_sources is None and not folder.is_dir():raise ValueError('策略文件夹不存在：'+str(folder))
 profiles=[];entries={};exits={};sizers={};seen=set()
 wanted={os.path.normcase(os.path.abspath(p)) for p in source_files} if source_files is not None else None
 paths=map(Path,frozen_sources) if frozen_sources is not None else folder.glob('*.py')
 for path in sorted(paths):
  if wanted is not None and os.path.normcase(str(path)) not in wanted:continue
  if path.name.startswith('_') or path.name.lower()=='safety.py':continue
  try:
   source=frozen_sources[str(path)] if frozen_sources is not None else path.read_text(encoding='utf-8-sig')
   module=types.ModuleType('btc_strategy_'+path.stem);module.__file__=str(path)
   exec(compile(source,str(path),'exec'),module.__dict__)
   if not getattr(module,'ENABLED',True):continue
   profile=copy.deepcopy(module.STRATEGY)
   if profile['name'] in seen:raise ValueError('策略名称重复：'+profile['name'])
   if not callable(getattr(module,'decide',None)):raise ValueError('缺少decide(context)函数')
   test=copy.deepcopy(settings);test['profiles']=[profile];validate(test)
   profile['_source_file']=str(path);profile['_source_sha256']=hashlib.sha256(source.encode()).hexdigest()
   seen.add(profile['name']);profiles.append(profile);entries[profile['name']]=module.decide
   if callable(getattr(module,'should_exit',None)):exits[profile['name']]=module.should_exit
   if callable(getattr(module,'position_size',None)):sizers[profile['name']]=module.position_size
  except Exception as error:raise ValueError(path.name+'：'+str(error)) from error
 if not profiles:raise ValueError('文件夹里没有启用的策略.py文件')
 STRATEGY_SIGNALS.clear();STRATEGY_SIGNALS.update(entries);STRATEGY_EXITS.clear();STRATEGY_EXITS.update(exits);STRATEGY_SIZERS.clear();STRATEGY_SIZERS.update(sizers)
 return profiles


def market_features(h,book):
 return top_tuple_to_dict(extract_top_of_book(book,h.precision,h.yes_up))


def strategy_context(h,ms,p,info,market=None,state=None,position=None,account=None):
 anchor=h.current['start']*1000;price=info['reference'];price_view=h.price_view(ms)
 at_open=price_view.value_at_ms(anchor);before_open=price_view.value_at_ms(anchor-p['trend_lookback']*1000)
 trend_start=price_view.value_at_ms(ms-p['trend_lookback']*1000);fee_rate=h.fee(int(h.current['market_id']),ms)
 round_view=h.round_view(ms)
 strategy_state=state if state is not None else {'session':{},'round':{},'continuous':{}}
 prepare_strategy_state(strategy_state,price_view.segment_id)
 book_view=h.book_view(ms)
 context=dict(info,api_version=API_VERSION,capabilities=CAPABILITIES,params=p,
  elapsed=(ms-anchor)/1000,remaining=(h.current['end']*1000-ms)/1000,
  prior_trend=at_open-before_open if at_open is not None and before_open is not None else None,
  trend=price-trend_start if price is not None and trend_start is not None else None,fee_rate_bps=fee_rate,
  price=price_view,book=book_view,
  rounds=round_view,fees=FeeView(fee_rate),data_quality=data_quality(price_view,round_view,p,(ms-anchor)/1000),
  state=strategy_state,round={'id':h.current['id'],'start':h.current['start'],'end':h.current['end'],'target':info['target']},
  position=position,account=account or build_account_context(0.0,0.0,0.0,h.c.get('_safety_limits') or {}))
 context.update(h.spot_context(ms,price))
 context.update(h.statistical_features(ms,price));context.update(market or {})
 if p.get('requires_round_history'):
  context['recent_rounds']=round_view.at_elapsed(context['elapsed'],p.get('stability_lookback_seconds',3600))
 return context


def signal(h,s,p,market=None,state=None,account=None):
 ms=s['_ms'];price=h.ref(ms);target=s.get('target_price')
 if price is None or target is None:return None,None
 old=h.ref(ms-p['lookback']*1000)
 if old is None:return None,None
 delta=price-old;speed=delta/p['lookback'];distance=price-target
 info=dict(reference=price,target=target,distance=distance,impulse=delta,speed=speed)
 plugin=h.signals.get(p['name'])
 if plugin:
  context=strategy_context(h,ms,p,info,market,state,account=account)
  if not context['data_quality']['ready']:
   info['data_quality']=context['data_quality'];return None,info
  answer=normalize_entry_decision(plugin(context))
  info.update(trend=context['trend'],prior_trend=context['prior_trend'])
  return answer,info
 if p['mode']=='late_hold':return (normalize_entry_decision('up' if distance>0 else 'down'),info) if abs(distance)>=p['min_distance'] and distance else (None,info)
 if p['mode']=='open_bias':
  # Historical interval ending exactly at this round's start, no future daily trend.
  anchor=h.current['start']*1000;a=h.ref(anchor);b=h.ref(anchor-p['trend_lookback']*1000)
  if a is None or b is None:return None,info
  trend=a-b
  if abs(trend)<p['min_impulse'] or abs(trend)/p['trend_lookback']<p['min_speed']:return None,info
  return normalize_entry_decision('up' if trend>0 else 'down'),info
 if abs(delta)<p['min_impulse'] or abs(speed)<p['min_speed'] or abs(distance)<p['min_distance']:return None,info
 if sign(delta)!=sign(distance):return None,info
 if p['mode']=='reversal_trend':
  trend_start=h.ref(ms-p['trend_lookback']*1000)
  if trend_start is None or sign(price-trend_start)!=sign(delta):return None,info
 if p['mode'] in ('reversal','reversal_trend'):return normalize_entry_decision('down' if delta>0 else 'up'),info
 return normalize_entry_decision('up' if delta>0 else 'down'),info


def _empty_trade(p,r,reason='no_signal',start=None):
 return dict(strategy=p['name'],round_id=r['id'],start=start or local(r['start']),
  status='no_entry',reason=reason,entry_time='',exit_time='',side='',cost=0.,returned=None,pnl=None,
  flipped=False,entry_reference=None,entry_distance=None,entry_impulse=None,entry_speed=None,entry_ask=None,entry_bid=None,fees_usdt=0.)


def simulate_round(h,r,p,c,cash,risk_state=None,strategy_state=None,checkpoint=None):
 rows=h.by_round.get(r['id'],[]);result=_empty_trade(p,r)
 if not rows:return result
 strategy_state=strategy_state or {'session':{},'round':{},'continuous':{}};strategy_state['round']={}
 positions={};cost=0.;proceeds=0.;entry_ms=None;entry_elapsed=None;entry_plan=None;peak_pnl=None;flip=False;trace=[];gap=False;last_ms=None;needs_marks=False
 cutoff=(r['end']-p['exit_remaining'])*1000
 base_lat=int(c['latency_ms']);lat=max(base_lat,int(getattr(h,'speed_bump_ms',0))) if base_lat>0 else 0
 slip_bps=float(c.get('slippage_bps',DEFAULT_SLIPPAGE_BPS) or 0)
 limits=c.get('_safety_limits') or {}
 allow_reentry=bool(limits.get('allow_reentry',False)) and bool(p.get('allow_reentry',False))
 next_sell_retry_ms=0
 # Whole-round diagnostics are independent of the observations this trade needed.
 def mark_gap(when,why):
  nonlocal gap
  if gap or why in ('market_not_open','outside_round','insufficient_sell_depth'):return
  gap=True
  result.update(data_gap_time=local(when/1000),data_gap_reason=why)
 def sell_limits_at(decision_ms):
  db_book,_=h.book(decision_ms)
  if db_book is None:return None
  limits={}
  for s_side in positions:
   top_p,_=h.top_of_book(db_book,s_side,False)
   if top_p is not None and 0.0<top_p<1.0:
    limits[s_side]=sell_limit_price(top_p,slip_bps)
   else:
    s_bids=h.levels(db_book,s_side,False)
    if s_bids:limits[s_side]=sell_limit_price(s_bids[0][0],slip_bps)
  return limits
 def liquidate(ms,record_fees=False,limit_prices=None):
  b,why=h.book(ms);fee=h.fee(int(r['market_id']),ms)
  if b is None:return None,why
  if fee is None:return None,'missing_fee'
  total=0.;paid=0.
  for side,qty in positions.items():
   details={}
   top_p,top_q=h.top_of_book(b,side,False)
   if top_p is not None and top_q is not None and 0.0<top_p<1.0 and top_q>=float(qty) and (not limit_prices or side not in limit_prices or top_p>=limit_prices[side]-1e-12):
    value=sell(((top_p,top_q),),qty,fee,details)
   else:
    s_levels=h.levels(b,side,False)
    if limit_prices and side in limit_prices:s_levels=filter_sell_levels(s_levels,limit_prices[side])
    value=sell(s_levels,qty,fee,details)
   paid+=details.get('fees_usdt',0.)
   if value is None:return None,'insufficient_sell_depth'
   total+=value
  if record_fees:result['fees_usdt']+=paid
  return total,'ok'
 processed_strategy_seconds=set()
 for recorded_sample in rows:
  if checkpoint:checkpoint()
  # Recorder samples arrive at a variable phase within each second. Replaying
  # directly at sample_ms made brief quote transitions eligible in only one of
  # live/history. Both engines now decide at the same mid-second phase.
  strategy_second=int(recorded_sample[_S_MS]//1000)
  ms=strategy_second*1000+STRATEGY_TICK_OFFSET_MS
  if recorded_sample[_S_IMP] and needs_marks and ms>=entry_ms:
   mark_gap(ms,'imputed_sample')
  if strategy_second in processed_strategy_seconds or recorded_sample[_S_MS]>ms:continue
  processed_strategy_seconds.add(strategy_second)
  s={'_ms':ms,'target_price':recorded_sample[_S_TGT]}
  elapsed=(ms-r['start']*1000)/1000
  if entry_ms is None:
   if not p['entry_start']<=elapsed<=p['entry_end']:continue
   decision_book,why=h.book(ms)
   if decision_book is None:result['reason']=why;continue
   acct=build_account_context(cash,(risk_state or {}).get('daily_realized_pnl',0.0),(risk_state or {}).get('total_realized_pnl',0.0),limits,risk_state=risk_state,now_ms=ms)
   entry_plan,info=signal(h,s,p,h.market_features_for(decision_book),strategy_state,account=acct)
   if entry_plan is None:
    if info and info.get('data_quality'):
     result['reason']='data_quality:'+','.join(info['data_quality']['reasons'])
    continue
   side=entry_plan['side']
   ask_p,ask_q=h.top_of_book(decision_book,side,True);bid_p,bid_q=h.top_of_book(decision_book,side,False)
   if ask_p is None or bid_p is None or not (0.0<ask_p<1.0 and 0.0<bid_p<1.0):
    asks=h.levels(decision_book,side,True);bids=h.levels(decision_book,side,False)
    if not asks or not bids:result['reason']='empty_top';continue
    ask_p,ask_q=asks[0];bid_p,bid_q=bids[0]
   if not p['min_entry_ask']<=ask_p<=p['max_entry_ask'] or ask_p-bid_p>p['max_spread']:continue
   amount=float(entry_plan.get('amount',p['stake']));sizer=h.sizers.get(p['name'])
   if sizer:
    amount=sizer(dict(params=p,side=side,elapsed=elapsed,remaining=(r['end']*1000-ms)/1000,
      reference=info['reference'],target=info['target'],distance=info['distance'],impulse=info['impulse'],speed=info['speed'],
      trend=info.get('trend'),prior_trend=info.get('prior_trend'),
      ask=ask_p,bid=bid_p,spread=ask_p-bid_p,ask_depth=ask_q,bid_depth=bid_q,available_cash=cash))
    if not finite(amount) or amount<=0:raise ValueError(p['name']+' position_size须返回正数金额')
    amount=float(amount)
   if not limits.get('unbounded_cash') and cash<amount:result['reason']='insufficient_cash';continue
   refusal=safety_order(c,risk_state,amount,cash,0,'entry_buy',now_ms=ms)
   if refusal:result['reason']='safety:'+refusal;continue
   arrival=ms+lat
   if arrival+PRE_CLOSE_BUY_GUARD_MS>=r['end']*1000:result['reason']='too_close_to_expiry';continue
   if not entry_plan.get('hold_to_settlement') and arrival>=cutoff:continue
   limit_price=buy_limit_price(ask_p,slip_bps)
   b,why=h.book(arrival);fee=h.fee(int(r['market_id']),arrival)
   if b is None or fee is None:
    result['reason']=why if b is None else 'missing_fee'
    if not allow_reentry:break
    continue
   details={}
   ex_p,ex_q=h.top_of_book(b,side,True)
   if ex_p is not None and ex_q is not None and 0.0<ex_p<1.0 and ex_p<=limit_price+1e-12 and ex_q>=amount/ex_p:
    arrival_best_ask=float(ex_p)
    min_ask_floor=p.get('min_entry_ask')
    if min_ask_floor is not None and arrival_best_ask<float(min_ask_floor)-0.05-1e-9:
     result['reason']='flash_crash_below_min_ask'
     if not allow_reentry:break
     continue
    qty=buy(((ex_p,ex_q),),amount,fee,details)
   else:
    raw_asks=h.levels(b,side,True);exec_asks=filter_buy_levels(raw_asks,limit_price)
    arrival_best_ask=float(exec_asks[0][0]) if exec_asks else None
    min_ask_floor=p.get('min_entry_ask')
    if arrival_best_ask is not None and min_ask_floor is not None and arrival_best_ask<float(min_ask_floor)-0.05-1e-9:
     del raw_asks
     result['reason']='flash_crash_below_min_ask'
     if not allow_reentry:break
     continue
    qty=buy(exec_asks,amount,fee,details)
   if qty is None:
    if 'raw_asks' not in locals():raw_asks=h.levels(b,side,True)
    result['reason']='slippage_limit_cancelled' if buy(raw_asks,amount,fee) is not None else 'insufficient_buy_depth'
    del raw_asks
    if not allow_reentry:break
    continue
   if 'raw_asks' in locals():del raw_asks
   result['fees_usdt']+=details['fees_usdt']
   positions={side:qty};cost=amount;entry_ms=arrival;entry_elapsed=elapsed;last_ms=arrival
   needs_marks=not entry_plan.get('hold_to_settlement') or limits.get('max_round_loss_usdt') is not None
   result.update(status='holding',reason='',entry_time=local(arrival/1000),side=side,cost=cost,
    entry_reference=info['reference'],entry_distance=info['distance'],entry_impulse=info['impulse'],entry_speed=info['speed'],
    entry_ask=arrival_best_ask if arrival_best_ask is not None else ask_p,entry_bid=bid_p)
   trace.append(dict(time=local(ms/1000),event='buy',side=side,amount=amount,net_shares=qty))
   continue
  if ms<entry_ms:continue
  if needs_marks and ms-last_ms>2000:mark_gap(last_ms+1000,'monitoring_gap')
  last_ms=ms
  if entry_plan and entry_plan.get('hold_to_settlement'):
   mark,mark_reason=liquidate(ms)
   if mark is None and needs_marks:mark_gap(ms,mark_reason)
   if mark is not None:
    mark_pnl=proceeds+mark-cost;trace.append(dict(time=local(ms/1000),event='mark',liquidation_net=mark,total_net_pnl=mark_pnl))
    forced=safety_exit(c,mark_pnl)
    if forced and ms>=next_sell_retry_ms:
     realized,why=liquidate(ms+lat,record_fees=True,limit_prices=sell_limits_at(ms))
     if realized is None:
      mark_gap(ms+lat,why)
      result['reason']='safety_exit_unavailable:'+why
      next_sell_retry_ms=ms+max(lat,1500)
      continue
     proceeds+=realized;positions={};result.update(status='closed_with_gap' if gap else 'closed',reason=forced,exit_time=local((ms+lat)/1000),returned=proceeds,pnl=proceeds-cost,cost=cost);break
   continue
  value,why=liquidate(ms)
  if value is None:
   mark_gap(ms,why)
   if ms>=cutoff:
    result['reason']='exit_unavailable:'+why
    break
   continue
  pnl=proceeds+value-cost
  peak_pnl=pnl if peak_pnl is None else max(peak_pnl,pnl)
  trace.append(dict(time=local(ms/1000),event='mark',liquidation_net=value,total_net_pnl=pnl))
  exit_plugin=h.exits.get(p['name'])
  forced=safety_exit(c,pnl)
  if forced:trigger=forced
  elif exit_plugin:
   position_context={'side':next(iter(positions)) if positions else None,'cost':cost,'shares':sum(positions.values()),'entry_elapsed':entry_elapsed,'net_profit':pnl,'peak_net_profit':peak_pnl,'drawdown_from_peak':peak_pnl-pnl if peak_pnl is not None else 0.,'age_seconds':(ms-entry_ms)/1000,'hold_to_settlement':False,'metadata':(entry_plan or {}).get('metadata',{})}
   exit_reference=h.ref(ms);exit_distance=exit_reference-r['target'] if exit_reference is not None and r['target'] is not None else None
   exit_acct=build_account_context(cash+proceeds-cost,(risk_state or {}).get('daily_realized_pnl',0.0),(risk_state or {}).get('total_realized_pnl',0.0),limits,risk_state=risk_state,now_ms=ms)
   exit_context=strategy_context(h,ms,p,dict(reference=exit_reference,target=r['target'],distance=exit_distance,impulse=0.,speed=0.),h.market_features_for(h.book(ms)[0]),strategy_state,position_context,account=exit_acct)
   if exit_context['data_quality']['required_continuous_seconds'] and exit_reference is None:
    mark_gap(ms,'missing_exit_reference')
   exit_context.update(net_profit=pnl,peak_net_profit=peak_pnl,entry_elapsed=entry_elapsed,gross_cost=cost)
   trigger=normalize_exit_decision(exit_plugin(exit_context))
   if trigger is None and ms>=cutoff:trigger='time_exit'
  else:
   trigger='take_profit' if p['tp'] is not None and pnl>=p['tp'] else 'stop_loss' if p['stop_loss'] is not None and pnl<=-p['stop_loss'] else 'time_exit' if ms>=cutoff else None
  if trigger and ms>=next_sell_retry_ms:
   realized,why=liquidate(ms+lat,record_fees=True,limit_prices=sell_limits_at(ms))
   if realized is None:
    mark_gap(ms+lat,why)
    result['reason']='exit_unavailable:'+why
    next_sell_retry_ms=ms+max(lat,1500)
    continue
   proceeds+=realized;positions={};result.update(status='closed_with_gap' if gap else 'closed',reason=trigger,exit_time=local((ms+lat)/1000),returned=proceeds,pnl=proceeds-cost,cost=cost);break
  # First strategy: a single opposite purchase, followed by a separate original-side sale.
  if p['flip_multiple'] and not flip and len(positions)==1:
   current=next(iter(positions));now=h.ref(ms);old=h.ref(ms-p['lookback']*1000)
   if now is None or old is None:
    mark_gap(ms,'missing_flip_reference')
    continue
   if abs(now-old)>=p['flip_min_impulse'] and sign(now-old)==(-1 if current=='up' else 1):
    other='down' if current=='up' else 'up';amount=cost*p['flip_multiple']
    if ms+lat+PRE_CLOSE_BUY_GUARD_MS>=r['end']*1000:continue
    if not limits.get('unbounded_cash') and cash+proceeds-cost<amount:continue
    refusal=safety_order(c,risk_state,amount,cash+proceeds-cost,cost,'flip_buy',now_ms=ms)
    if refusal:continue
    dec_book,_=h.book(ms)
    if dec_book is None:continue
    other_asks=h.levels(dec_book,other,True);curr_bids=h.levels(dec_book,current,False)
    if not other_asks or not curr_bids:continue
    buy_lim=buy_limit_price(other_asks[0][0],slip_bps);sell_lim=sell_limit_price(curr_bids[0][0],slip_bps)
    b,why=h.book(ms+lat);fee=h.fee(int(r['market_id']),ms+lat)
    if b is None or fee is None:
     mark_gap(ms+lat,why if b is None else 'missing_fee')
     continue
    details={};qty=buy(filter_buy_levels(h.levels(b,other,True),buy_lim),amount,fee,details)
    if qty is None:continue
    result['fees_usdt']+=details['fees_usdt']
    positions[other]=qty;cost+=amount;flip=True;result['flipped']=True
    trace.append(dict(time=local((ms+lat)/1000),event='buy_opposite',side=other,amount=amount,net_shares=qty))
    # Live paper execution submits the opposite buy and original-side sell at
    # the same due snapshot. Replay must use the same timestamp and book.
    b,why=h.book(ms+lat);fee=h.fee(int(r['market_id']),ms+lat)
    details={};got=sell(filter_sell_levels(h.levels(b,current,False),sell_lim),positions[current],fee,details) if b is not None and fee is not None else None
    if got is None:
     if b is None or fee is None:mark_gap(ms+lat,why if b is None else 'missing_fee')
     result['reason']='flip_original_sale_failed';break
    result['fees_usdt']+=details['fees_usdt']
    proceeds+=got;del positions[current]
    trace.append(dict(time=local((ms+2*lat)/1000),event='sell_original',side=current,net_return=got))
    entry_ms=ms+lat;last_ms=entry_ms
 if positions:
  # A binary position that could not be sold does not disappear. Live paper
  # settles every still-open position at expiry, so replay must do the same for
  # momentum strategies instead of hiding the outcome as unresolved.
  payouts=price_payout_factors(r['target'],r['final'])
  if payouts is not None:
   proceeds+=positions.get('up',0)*payouts[0]+positions.get('down',0)*payouts[1]
   settlement_reason='settlement' if (entry_plan and entry_plan.get('hold_to_settlement')) or p['mode']=='late_hold' else 'settlement_after_exit_unavailable'
   result.update(status='closed_with_gap' if gap else 'closed',reason=settlement_reason,exit_time=local(r['end']),returned=proceeds,pnl=proceeds-cost,cost=cost,payout_factors=list(payouts))
  else:result.update(status='unresolved',reason='missing_final',cost=cost)
 result['trace']=trace;result['cost']=cost
 return result


def write_csv(path,rows,fields):
 with path.open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows)


def write_backtest_export(destination,output_dirs,strategy_files,summary_rows,manifest):
 destination=Path(destination)
 with zipfile.ZipFile(destination,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
  seen=set()
  for folder in output_dirs:
   folder=Path(folder)
   if not folder.is_dir():continue
   prefix=Path('回测结果')/folder.name
   for source in folder.rglob('*'):
    if source.is_file():archive.write(source,(prefix/source.relative_to(folder)).as_posix())
  for source in strategy_files:
   if isinstance(source,tuple):
    filename,content=source
    if filename not in seen:
     arc_path=filename if filename.startswith('安全策略/') else (Path('策略文件')/filename).as_posix()
     archive.writestr(arc_path,content)
     seen.add(filename)
    continue
   source=Path(source)
   if not source.is_file() or source.name in seen:continue
   seen.add(source.name);archive.write(source,(Path('策略文件')/source.name).as_posix())
  fields=['strategy','period','fees_usdt','risk_status','eligible_complete_rounds','excluded_incomplete_rounds',
          'known_net_profit','closed_rounds','winning_rounds','losing_rounds','uncertain_rounds','max_realized_drawdown']
  stream=io.StringIO(newline='');writer=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore')
  writer.writeheader();writer.writerows(summary_rows)
  archive.writestr('当前显示汇总.csv','\ufeff'+stream.getvalue())
  archive.writestr('导出说明.json',json.dumps(manifest,ensure_ascii=False,indent=2))
  archive.writestr('README.txt','本压缩包用于分析和修改策略。\n原始数据库体积较大，未复制进压缩包；其路径记录在“导出说明.json”。\n回测结果包含总汇总、逐局交易、参数及成交轨迹。\n按局号 round_id 关联 round_coverage.csv 和 trades.csv。前者记录全局采样和排除原因，后者的 data_gap_time 和 data_gap_reason 记录持仓期间首次相关缺口。\n')


def validate_downloaded_database(path):
 path=Path(path)
 if not path.is_file() or path.stat().st_size<=0:raise ValueError('下载文件不存在或为空')
 db=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=20)
 try:
  check=db.execute('PRAGMA quick_check').fetchone()
  if not check or str(check[0]).lower()!='ok':raise ValueError('SQLite quick_check失败：'+str(check[0] if check else '无结果'))
  required={'rounds','samples','frames','stream_events','metadata','fee_history'}
  actual={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
  missing=required-actual
  if missing:raise ValueError('数据库缺少表：'+', '.join(sorted(missing)))
  count=int(db.execute('SELECT COUNT(*) FROM samples').fetchone()[0])
  row=db.execute('SELECT MAX(COALESCE(reference_event_ms,sample_ms,ts*1000)) FROM samples').fetchone()
  latest=int(row[0]) if row and row[0] is not None else None
  if count<=0 or latest is None:raise ValueError('数据库没有有效采样')
  return dict(bytes=path.stat().st_size,samples=count,latest_ms=latest)
 finally:db.close()



def complete_round(h,r):
 rows=h.by_round.get(r['id'],[])
 buckets={int(row[_S_TS]) for row in rows if r['start']<=row[_S_TS]<r['end']}
 imputed={int(row[_S_TS]) for row in rows if row[_S_IMP] and r['start']<=row[_S_TS]<r['end']}
 actual_buckets=buckets-imputed
 expected=set(range(int(r['start']),int(r['end'])))
 reasons=[]
 quarantine=round_quality_reason(r['start'],r['end'])
 if quarantine:reasons.append(quarantine)
 if abs(r['end']-r['start']-300)>.01:reasons.append('not_300s_round')
 missing=len(expected-buckets)
 if missing:reasons.append('missing_seconds:'+str(missing))
 if imputed:reasons.append('imputed_seconds:'+str(len(imputed)))
 if r['target'] is None:reasons.append('missing_target')
 if r['final'] is None:reasons.append('missing_final')
 bad_target=bad_ref=bad_book=bad_fee=0
 for row in rows:
  if not r['start']<=row[_S_TS]<r['end']:continue
  ms=row[_S_MS]
  bad_target+=row[_S_TGT] is None
  bad_ref+=h.ref(ms) is None
  bad_book+=h.book(ms)[0] is None
  bad_fee+=h.fee(int(r['market_id']),ms) is None
 if bad_target:reasons.append('missing_target_samples:'+str(bad_target))
 if bad_ref:reasons.append('missing_reference_samples:'+str(bad_ref))
 if bad_book:reasons.append('missing_book_samples:'+str(bad_book))
 if bad_fee:reasons.append('missing_fee_samples:'+str(bad_fee))
 # Window mode excludes real sampler holes and missing settlement metadata.
 # Per-second target/reference/book/fee startup delays stay visible in the
 # report, while signal freshness and the strategy data-quality gate prevent
 # those unavailable seconds from being used for a decision.
 window_complete=(quarantine is None and missing==0 and len(imputed)<=MAX_IMPUTED_SAMPLE_SECONDS and
                  len(expected)==300 and r['target'] is not None and r['final'] is not None)
 strict_complete=not reasons
 return dict(round_id=r['id'],start=local(r['start']),complete=strict_complete if h.c.get('coverage_mode','strict')=='strict' else window_complete,strict_complete=strict_complete,window_complete=window_complete,
             recorded_seconds=len(actual_buckets),imputed_seconds=len(imputed),missing_seconds=missing,reason=';'.join(reasons) or 'complete')


class BacktestCancelled(Exception):
 pass


def _avail_ram_mb():
 if os.name!='nt':return None
 try:
  import ctypes
  class _MemStat(ctypes.Structure):
   _fields_=[('dwLength',ctypes.c_ulong),('dwMemoryLoad',ctypes.c_ulong),('ullTotalPhys',ctypes.c_ulonglong),
    ('ullAvailPhys',ctypes.c_ulonglong),('ullTotalPageFile',ctypes.c_ulonglong),('ullAvailPageFile',ctypes.c_ulonglong),
    ('ullTotalVirtual',ctypes.c_ulonglong),('ullAvailVirtual',ctypes.c_ulonglong),('ullAvailExtendedVirtual',ctypes.c_ulonglong)]
  st=_MemStat();st.dwLength=ctypes.sizeof(st)
  if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
   return float(st.ullAvailPhys)/(1024.0*1024.0)
 except Exception:
  pass
 return None



def _build_live_rank_row(name,st,risk_ev,meta,done_rounds,total_rounds):
 closed=st['closed']
 return {
  'strategy':name,
  'series_short':meta.get('series_short','旧系列'),
  'series_label':meta.get('series_label','旧系列'),
  'category_short':meta.get('category_short','其他'),
  'daily_rows':[dict(row) for row in st.get('days',{}).values()],
  'risk_status':'回撤熔断' if risk_ev else '正常',
  'known_net_profit':st['net_pnl'] if st['has_eligible'] else None,
  'closed_rounds':closed,
  'winning_rounds':st['wins'],
  'losing_rounds':st['losses'],
  'win_rate':(st['wins']/closed) if closed>0 else None,
  'max_realized_drawdown':st['max_dd'],
  'done_rounds':done_rounds,
  'total_rounds':total_rounds,
 }



def _partition_profile_names(profiles,n_workers,remaining_rounds_by_name=None):
 shards=[[] for _ in range(n_workers)]
 loads=[0]*n_workers
 def estimated_weight(profile):
  name=str(profile['name']).upper()
  base=8 if name.startswith(('LGBM3','LGBM4')) else (4 if name.startswith('LGBM') else 1)
  rem=max(1,int((remaining_rounds_by_name or {}).get(profile['name'],1)))
  return base*rem
 # Longest-estimated-work first. A whole strategy remains in one process so
 # its cash, daily stops and path-dependent state stay chronological.
 for profile in sorted(profiles,key=estimated_weight,reverse=True):
  idx=min(range(n_workers),key=lambda i:(loads[i],len(shards[i])))
  shards[idx].append(profile['name']);loads[idx]+=estimated_weight(profile)
 return [s for s in shards if s]



def _parse_exit_ms(exit_time_str,fallback_ms):
 if exit_time_str:
  try:
   return int(datetime.strptime(exit_time_str,'%Y-%m-%d %H:%M:%S').replace(tzinfo=TZ).timestamp()*1000)
  except (TypeError,ValueError):
   pass
 return int(fallback_ms)


def _simulate_round_loop(h,rounds,c,profiles,checkpoint,on_progress,on_live,initial_states=None,cached_coverages=None,snapshot_prefix_len=0):
 import time
 coverage=[]
 results={};cash={};strategy_states={};daily_pnl={};total_pnl={};risk_events={};risk_trackers={};live_stats={};resume_idx={}
 limits=c.get('_safety_limits') or {}
 safety_update=getattr(SAFETY_MODULE,'update_risk_tracker',BUILTIN_SAFETY.update_risk_tracker)
 safety_shadow=getattr(SAFETY_MODULE,'record_shadow_trade',BUILTIN_SAFETY.record_shadow_trade)
 unbounded_cash=bool(limits.get('unbounded_cash',False))
 for p in profiles:
  pname=p['name']
  init=(initial_states or {}).get(pname)
  if init:
   resume_idx[pname]=int(init['resume_idx'])
   results[pname]=[dict(t) for t in init['results']]
   cash[pname]=float(init['cash'])
   for day,val in init.get('daily_pnl',{}).items():
    daily_pnl[(pname,day)]=float(val)
   total_pnl[pname]=float(init['total_pnl'])
   strategy_states[pname]=copy.deepcopy(init['strategy_state'])
   risk_events[pname]=copy.deepcopy(init['risk_event'])
   risk_trackers[pname]=copy.deepcopy(init['risk_tracker']) if init.get('risk_tracker') else BUILTIN_SAFETY.new_risk_tracker(total_pnl[pname])
   live_stats[pname]=copy.deepcopy(init['live_stats'])
  else:
   resume_idx[pname]=0
   results[pname]=[]
   cash[pname]=c['initial_cash']
   total_pnl[pname]=0.
   strategy_states[pname]={'session':{},'round':{},'continuous':{}}
   risk_events[pname]=None
   risk_trackers[pname]=BUILTIN_SAFETY.new_risk_tracker(0.)
   live_stats[pname]={'closed':0,'wins':0,'losses':0,'net_pnl':0.0,'equity':float(c['initial_cash']),'peak':float(c['initial_cash']),'max_dd':0.0,'has_eligible':False}
 min_resume=min(resume_idx.values(),default=0)
 meta_by_name={p['name']:{} for p in profiles}
 checkpoint_snapshots={}
 last_prog=0.0;last_live=0.0;total_rounds=len(rounds)
 for n,r in enumerate(rounds):
  checkpoint()
  if n<min_resume and cached_coverages and n in cached_coverages:
   coverage.append(cached_coverages[n])
   continue
  check=cached_coverages.get(n) if cached_coverages else None
  loaded=False
  if check is None:
   # Keep the independent coverage report accurate even on a stopped day.
   h.load_round(r)
   loaded=True
   check=complete_round(h,r)
  coverage.append(check)
  if not check['complete']:
   if snapshot_prefix_len>0 and n==snapshot_prefix_len-1:
    for p in profiles:
     pname=p['name']
     if resume_idx[pname]<snapshot_prefix_len:
      checkpoint_snapshots[pname]={'prefix_len':int(snapshot_prefix_len),'results':[dict(t) for t in results[pname]],'cash':cash[pname],
       'daily_pnl':{day:val for (pn,day),val in daily_pnl.items() if pn==pname},'total_pnl':total_pnl[pname],
       'strategy_state':copy.deepcopy(strategy_states[pname]),'risk_event':copy.deepcopy(risk_events[pname]),'risk_tracker':copy.deepcopy(risk_trackers[pname]),'live_stats':copy.deepcopy(live_stats[pname])}
   now_t=time.monotonic()
   if on_progress and (n==0 or n+1==total_rounds or now_t-last_prog>=0.1):
    last_prog=now_t;on_progress(n+1,total_rounds,True)
   if on_live and (n+1==total_rounds or now_t-last_live>=0.8):
    last_live=now_t
    on_live([_build_live_rank_row(p['name'],live_stats[p['name']],risk_events[p['name']],meta_by_name[p['name']],n+1,total_rounds) for p in profiles],n+1,total_rounds)
   continue
  start=local(r['start']);day=start[:10]
  for p in profiles:
   pname=p['name']
   if n<resume_idx[pname]:continue
   stats=live_stats[pname]
   stats['has_eligible']=True
   daykey=(pname,day)
   daily_row=stats.setdefault('days',{}).setdefault(day,dict(day=day,known_net_profit=0.,fees_usdt=0.,closed_rounds=0,winning_rounds=0,losing_rounds=0,risk_status='正常',note='计算中：每日阶段结果，逐笔记录完成后显示'))
   tracker=risk_trackers[pname]
   if tracker.get('peak_drawdown_halted'):
    daily_row['risk_status']='回撤熔断'
    results[pname].append(_empty_trade(p,r,'safety:peak_drawdown_limit',start))
    continue
   cd_until=tracker.get('cooldown_until_ms')
   if cd_until is not None and int(r['end']*1000)<=int(cd_until):
    results[pname].append(_empty_trade(p,r,'safety:loss_cooldown',start))
    continue
   is_shadow=bool(tracker.get('shadow_pause',False))
   checkpoint()
   if not loaded:
    h.load_round(r)
    loaded=True
   risk_state=dict(daily_realized_pnl=daily_pnl.get(daykey,0.),total_realized_pnl=total_pnl[pname],
    consecutive_losses=tracker.get('consecutive_losses',0),shadow_pause=is_shadow,
    shadow_wins=tracker.get('shadow_wins',0),is_shadow=is_shadow,cooldown_until_ms=cd_until,
    current_drawdown=tracker.get('current_drawdown',0.),peak_drawdown=tracker.get('current_drawdown',0.),
    peak_drawdown_halted=bool(tracker.get('peak_drawdown_halted',False)))
   eval_cash=max(float(c['initial_cash']),float(cash[pname])) if unbounded_cash else cash[pname]
   trade=simulate_round(h,r,p,c,eval_cash,risk_state,strategy_states[pname],checkpoint)
   if is_shadow:
    if trade['status'] in ('closed','closed_with_gap'):
     _,sh_ev=safety_shadow(tracker,float(trade['pnl'] or 0.0),limits)
     results[pname].append(_empty_trade(p,r,'safety:shadow_recovered' if sh_ev['shadow_recovered'] else 'safety:shadow_pause',start))
    else:
     results[pname].append(_empty_trade(p,r,'safety:shadow_pause',start))
    continue
   results[pname].append(trade)
   daily_row['fees_usdt']+=trade.get('fees_usdt',0.)
   if trade['status'] in ('closed','closed_with_gap'):
    # A gap makes the decision path uncertain, but a recorded exit still releases
    # capital and its realized result must count toward the risk stops.
    pnl_v=float(trade['pnl'] or 0.0)
    cash[pname]+=pnl_v;daily_pnl[daykey]=daily_pnl.get(daykey,0.)+pnl_v;total_pnl[pname]+=pnl_v
    exit_ms=_parse_exit_ms(trade.get('exit_time'),int(r['end']*1000))
    _,rk_ev=safety_update(tracker,pnl_v,exit_ms,limits)
    if rk_ev['peak_drawdown_triggered']:
     daily_row['risk_status']='回撤熔断'
     daily_row.setdefault('liquidation_time',trade.get('exit_time') or local(r['end']))
     daily_row.setdefault('liquidation_loss',rk_ev['current_drawdown'])
     if risk_events[pname] is None:
      risk_events[pname]=dict(time=trade.get('exit_time') or local(r['end']),day=day,round_id=r['id'],loss=rk_ev['current_drawdown'],kind='peak_drawdown_limit')
    daily_row['known_net_profit']+=pnl_v;daily_row['closed_rounds']+=1;daily_row['winning_rounds']+=pnl_v>0;daily_row['losing_rounds']+=pnl_v<0
    st=live_stats[pname];st['closed']+=1;st['net_pnl']+=pnl_v;st['equity']+=pnl_v
    if pnl_v>0:st['wins']+=1
    elif pnl_v<0:st['losses']+=1
    if st['equity']>st['peak']:st['peak']=st['equity']
    dd=st['peak']-st['equity']
    if dd>st['max_dd']:st['max_dd']=dd
   elif trade['status']=='unresolved':
    # No reliable exit exists, so reserve the gross outlay rather than free funds.
    cash[pname]-=max(0,trade['cost'])
  if snapshot_prefix_len>0 and n==snapshot_prefix_len-1:
   for p in profiles:
    pname=p['name']
    if resume_idx[pname]<snapshot_prefix_len:
     checkpoint_snapshots[pname]={'prefix_len':int(snapshot_prefix_len),'results':[dict(t) for t in results[pname]],'cash':cash[pname],
      'daily_pnl':{day:val for (pn,day),val in daily_pnl.items() if pn==pname},'total_pnl':total_pnl[pname],
      'strategy_state':copy.deepcopy(strategy_states[pname]),'risk_event':copy.deepcopy(risk_events[pname]),'risk_tracker':copy.deepcopy(risk_trackers[pname]),'live_stats':copy.deepcopy(live_stats[pname])}
  now_t=time.monotonic()
  if on_progress and (n==0 or n+1==total_rounds or now_t-last_prog>=0.1):
   last_prog=now_t;on_progress(n+1,total_rounds,False)
  if on_live and (n+1==total_rounds or now_t-last_live>=0.8):
   last_live=now_t
   on_live([_build_live_rank_row(p['name'],live_stats[p['name']],risk_events[p['name']],meta_by_name[p['name']],n+1,total_rounds) for p in profiles],n+1,total_rounds)
 return coverage,results,cash,risk_events,checkpoint_snapshots



_BACKTEST_CONTROL=None

def _init_backtest_worker(cancel_ev,pause_ev,descriptor,meta,rounds,cache_info=None):
 global _BACKTEST_CONTROL
 _BACKTEST_CONTROL=(cancel_ev,pause_ev,attach_columns(descriptor),meta,rounds,cache_info)

def _backtest_worker_shard(task):
 import time
 for name in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS'):
  os.environ[name]='1'
 # Keep normal process priority. The worker budget reserves CPU headroom;
 # demoting the entire pool starves it when other applications are busy.
 sid=int(task['shard_id']);cfg=copy.deepcopy(task['config'])
 folder=task['strategy_folder']
 safety_hash=cfg.get('_safety_sha256')
 safety_file=cfg.get('_safety_file') if cfg.get('_safety_source_sha256') else None
 load_safety(folder,cfg,safety_file=safety_file,frozen_safety_source=task.get('frozen_safety_source'))
 if safety_hash and cfg.get('_safety_sha256')!=safety_hash:raise ValueError('安全配置在任务启动后改变，请重新开始计算')
 profiles=task['profiles']
 cancel_ev,pause_ev,columns,meta,rounds,cache_info=_BACKTEST_CONTROL
 if cancel_ev.is_set():raise BacktestCancelled()
 files=[p['_source_file'] for p in profiles]
 loaded={p['name']:p for p in load_strategy_folder(folder,cfg,files,task.get('frozen_sources'))}
 for profile in profiles:
  actual=loaded.get(profile['name'])
  if actual is None or actual.get('_source_sha256')!=profile.get('_source_sha256'):raise ValueError('策略源码已改变，请重新读取：'+profile['name'])
 cfg['profiles']=profiles;cfg['parallel_backtest']=False
 progress_pipe=task['progress_pipe']
 next_control_check=[0.0]
 def checkpoint():
  # Polling shared flags is bounded so the inner
  # sample loop does not repeatedly acquire interprocess synchronization locks.
  now=time.monotonic()
  if now<next_control_check[0]:return
  next_control_check[0]=now+0.05
  if cancel_ev.is_set():raise BacktestCancelled()
  while pause_ev.is_set():
   if cancel_ev.is_set():raise BacktestCancelled()
   time.sleep(0.05)
  next_control_check[0]=time.monotonic()+0.05
 cache_path,cache_db_key,cached_round_ids,cached_coverages,snapshot_prefix_len=cache_info or (None,None,(),None,0)
 initial_states=task.get('initial_states')
 cache_db=open_cache_ro(cache_path) if cache_path else None
 db=sqlite3.connect(Path(cfg['database']).resolve().as_uri()+'?mode=ro',uri=True,timeout=20);db.row_factory=sqlite3.Row
 try:
  db.execute('BEGIN')
  checkpoint()
  h=History(db,cfg,(columns,meta),cache_db=cache_db,cache_db_key=cache_db_key,cached_round_ids=cached_round_ids)
  progress_pipe.send(('ready',sid))
  last_p=[0.0]
  def on_prog(done_n,tot_n,inc):
   nt=time.monotonic()
   if done_n<=1 or done_n==tot_n or nt-last_p[0]>=0.4:
    last_p[0]=nt;progress_pipe.send(('prog',sid,done_n,tot_n,inc))
  def on_live(rows,done_n,tot_n):
   progress_pipe.send(('live',sid,done_n,tot_n,rows))
  coverage,results,cash,risk_events,ckpts=_simulate_round_loop(h,rounds,cfg,profiles,checkpoint,on_prog,on_live,initial_states=initial_states,cached_coverages=cached_coverages,snapshot_prefix_len=snapshot_prefix_len)
  return sid,results,cash,risk_events,(coverage if sid==0 else None),ckpts
 finally:
  if cache_db is not None:cache_db.close()
  db.close()



def _backtest_rounds(db,c,spans,checkpoint):
 # Metadata and samples come from the same read transaction. Never fan out
 # raw market JSON to every worker, only the precision used in load_round.
 start=c.get('_range_start_ms',float('-inf'));end=c.get('_range_end_ms',float('inf'))
 selected=[]
 for i,row in enumerate(db.execute('SELECT id,start,end,market_id,target,final,yes_name,raw FROM rounds WHERE start>=? AND end<=? ORDER BY start',(start/1000,end/1000))):
  if i%128==0:checkpoint()
  if row['id'] not in spans:continue
  if c['day'] and local(row['start'])[:10]!=c['day']:continue
  if c['beijing_hours'] and datetime.fromtimestamp(row['start'],TZ).hour not in c['beijing_hours']:continue
  r=dict(row)
  meta=_market_metadata(r)
  r['_precision']=int(meta.get('decimalPrecision',4))
  r['_speed_bump_ms']=market_speed_bump_ms(meta,int(r['start']*1000))
  del r['raw']
  selected.append(r)
 if not selected:raise ValueError('选定范围内没有带采样的完整五分钟窗口，请扩大时间范围。')
 return selected


def _market_metadata(r):
 mid=int(r['market_id'])
 raw=json.loads(r['raw'])
 return next((m for m in raw.get('markets',[]) if int(m['id'])==mid),{})

def _market_precision(r):
 return int(_market_metadata(r).get('decimalPrecision',4))

def _market_speed_bump_ms(r):
 return market_speed_bump_ms(_market_metadata(r),int(r['start']*1000))


def _backtest_workers(c,round_count):
 profiles=c['profiles']
 if (round_count<6 or len(profiles)<2 or not c.get('parallel_backtest',True)
     or not c.get('strategy_folder') or not all(p.get('_source_file') for p in profiles)):
  return 1
 # Sample tables are shared. Allow for private model state, per-round depth
 # caches and trade records. Leave capacity for the UI and other applications.
 cpu=os.cpu_count() or 4
 requested=int(c.get('parallel_workers') or 0)
 budget=min(61 if os.name=='nt' else cpu,max(1,cpu-2))
 workers=min(len(profiles),budget,requested if requested>0 else max(2,cpu//2))
 available=_avail_ram_mb()
 if available is not None:
  per_worker=384+round_count*max(1,math.ceil(len(profiles)/workers))*0.004
  workers=min(workers,max(1,int((available-3072)//per_worker)))
 return workers


def _run_parallel(c,columns,meta,rounds,workers,control,checkpoint,progress,preparing,on_live_update,cache_info=None,initial_states=None,done_live_rows=None):
 import concurrent.futures
 import time
 from multiprocessing.connection import wait
 mp_ctx=multiprocessing.get_context('spawn')
 total=len(rounds)
 rem_by_name={p['name']:total-int((initial_states or {}).get(p['name'],{}).get('resume_idx',0)) for p in c['profiles']}
 shards=_partition_profile_names(c['profiles'],workers,rem_by_name)
 live={row['strategy']:row for row in (done_live_rows or ())};done=[0]*workers;ready=set()
 results={};cash={};risk_events={};coverage=[];ckpts={}
 cfg={k:v for k,v in c.items() if k!='profiles'}
 cfg['profiles']=[]
 preparing('正在共享 {:,} 条采样，{} 局，{} 个策略'.format(len(columns['times']),total,len(c['profiles'])))
 with share_columns(columns,checkpoint) as descriptor:
  columns.clear()
  checkpoint()
  cancel_ev=mp_ctx.Event();pause_ev=mp_ctx.Event()
  channels=[mp_ctx.Pipe(duplex=False) for _ in shards]
  readers=[pair[0] for pair in channels]
  tasks=[dict(shard_id=sid,progress_pipe=channels[sid][1],config=cfg,strategy_folder=str(c['strategy_folder']),
              profiles=[p for p in c['profiles'] if p['name'] in names],
              initial_states={nm:initial_states[nm] for nm in names if initial_states and nm in initial_states}) for sid,names in enumerate(shards)]
  frozen=(control or {}).get('frozen_sources')
  frozen_safety=(control or {}).get('frozen_safety_source')
  for task in tasks:
   if frozen is not None:
    task['frozen_sources']={p['_source_file']:frozen[p['_source_file']] for p in task['profiles']}
   if frozen_safety is not None:
    task['frozen_safety_source']=frozen_safety
  preparing('正在启动 %d 个计算进程，加载所选策略'%workers)
  try:
   with concurrent.futures.ProcessPoolExecutor(max_workers=workers,mp_context=mp_ctx,
       initializer=_init_backtest_worker,initargs=(cancel_ev,pause_ev,descriptor,meta,rounds,cache_info)) as pool:
    futs=[]
    try:
     for task in tasks:
      checkpoint()
      futs.append(pool.submit(_backtest_worker_shard,task))
     last_emit=0.0
     def receive(msg):
      kind,sid=msg[:2]
      if kind=='ready':
       ready.add(sid)
       if not any(done):preparing('计算进程就绪 %d/%d，正在载入首局盘口'%(len(ready),workers))
      else:
       done[sid]=msg[2]
       if kind=='live':
        for row in msg[4]:live[row['strategy']]=row
     pending=set(futs);last_wait=time.monotonic()
     while pending:
      if control is not None:
       if control['cancel'].is_set():raise BacktestCancelled()
       if control['pause'].is_set():pause_ev.set()
       else:pause_ev.clear()
      for pipe in wait(readers, timeout=.08):
       receive(pipe.recv())
       while pipe.poll():receive(pipe.recv())
      for f in tuple(pending):
       if not f.done():continue
       sid,res_s,cash_s,risk_s,cov_s,ckpt_s=f.result()
       pipe=readers[sid]
       while pipe.poll():receive(pipe.recv())
       pending.remove(f);done[sid]=total
       results.update(res_s);cash.update(cash_s);risk_events.update(risk_s)
       if ckpt_s:ckpts.update(ckpt_s)
       if cov_s is not None:coverage=cov_s
      now=time.monotonic()
      if not any(done) and now-last_wait>=1:
       last_wait=now
       preparing('计算进程就绪 %d/%d，%s'%(len(ready),workers,'正在载入首局盘口' if ready else '正在加载策略'))
      if any(done) and (not pending or now-last_emit>=.25):
       last_emit=now
       avg=int(round(sum(done)/workers))
       progress('并行(%d进程｜%d进程运行中) 已分析 %s / %s 局（最慢 %s，最快 %s）'%(workers,len(pending),avg,total,min(done),max(done)))
       if on_live_update and live:on_live_update(list(live.values()),avg,total,workers)
    finally:
     # Never leave a paused process or a pending progress write blocking
     # executor shutdown when another strategy fails or the user cancels.
     cancel_ev.set();pause_ev.clear()
     for f in futs:f.cancel()
     while any(not f.done() for f in futs):
      for pipe in wait(readers, timeout=.05):pipe.recv()
  finally:
   for reader,writer in channels:reader.close();writer.close()
 return coverage,results,cash,risk_events,ckpts


def daily_coverage_counts(rows):
 groups={}
 for row in rows:
  day=row.get('start','')[:10]
  if len(day)!=10:continue
  counts=groups.setdefault(day,[0,0,0,0])
  counts[0]+=1
  for i,key in enumerate(('complete','strict_complete','window_complete'),1):
   counts[i]+=str(row.get(key,'')).lower() in ('true','1')
 return groups


def display_trades(stream):
 for trade in csv.DictReader(stream):
  trade.pop('data_gap_time',None)
  trade.pop('data_gap_reason',None)
  yield trade


def discard_previous_reports(database,previous):
 # Only remove the simulator's own report files. Never traverse a user folder
 # or a linked directory just because its name looks like a timestamp.
 database=Path(database).resolve()
 root=database.parent/'simulation_results'
 candidates=set(previous)
 if root.is_dir() and root.resolve()==root:candidates.update(root.iterdir())
 for folder in candidates:
  if folder.parent.name!='simulation_results' or not folder.is_dir() or folder.resolve()!=folder:continue
  try:datetime.strptime(folder.name,'%Y%m%d_%H%M%S_%f')
  except ValueError:continue
  if not all((folder/name).is_file() for name in ('summary.csv','parameters.json','trades.csv','round_coverage.csv')):continue
  try:
   params=json.loads((folder/'parameters.json').read_text(encoding='utf-8'))
   if folder not in previous and Path(params['database']).resolve()!=database:continue
   trace_names={''.join(ch for ch in p['name'] if ch.isalnum() or ch in '_-')+'.json' for p in params['profiles']}
  except (ValueError,TypeError,KeyError,OSError):continue
  traces=folder/'traces'
  if traces.is_dir() and traces.resolve()==traces:
   for path in traces.glob('*.json'):
    if path.name in trace_names and path.is_file():path.unlink()
   if not any(traces.iterdir()):traces.rmdir()
  for name in ('summary.csv','parameters.json','trades.csv','round_coverage.csv'):(folder/name).unlink()
  if not any(folder.iterdir()):folder.rmdir()


def discard_partial_report(path):
 if not path:return
 folder=Path(path)
 if folder.parent.name!='simulation_results' or not folder.name.startswith('.partial_'):return
 if folder.is_dir() and folder.resolve()==folder:shutil.rmtree(folder,ignore_errors=True)


def run_backtest(c,progress=lambda s:None,control=None,on_live_update=None):
 def checkpoint():
  if control is None:return
  cancel,pause=control['cancel'],control['pause']
  if cancel.is_set():raise BacktestCancelled()
  while pause.is_set():
   if cancel.wait(.05):raise BacktestCancelled()
 c['data_quality_revision']=DATA_QUALITY_REVISION
 validate(c);path=Path(c['database']).expanduser()
 if c.get('strategy_folder') and not c.get('_safety_limits'):load_safety(c['strategy_folder'],c)
 checkpoint()
 if not path.is_file():raise ValueError('找不到数据库：'+str(path))
 import time
 since=time.monotonic()
 def preparing(message):
  progress('准备回测｜%s｜已用 %.1f 秒'%(message,time.monotonic()-since))
 preparing('正在检查数据库和时间范围')
 db=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=20);db.row_factory=sqlite3.Row
 try:
  db.execute('BEGIN')
  required={'samples','rounds','frames','stream_events','fee_history'}
  actual={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
  if not required<=actual:raise ValueError('数据库缺少v2完整盘口表：'+str(required-actual))
  columns,meta=prepare_history(db,c,MAX_IMPUTED_SAMPLE_SECONDS,checkpoint,preparing)
  preparing('正在核对回测范围和各局盘口精度')
  rounds=_backtest_rounds(db,c,meta['spans'],checkpoint)
  checkpoint()
  workers=_backtest_workers(c,len(rounds))
  cache_path,cached_round_ids,round_fingerprints=ensure_round_cache(path,rounds,c,db=db,workers=workers,checkpoint=checkpoint,progress=preparing)
  cache_db_key=db_key_for(path) if cache_path else None
  immutable_prefix_len=0
  while immutable_prefix_len<len(rounds) and str(rounds[immutable_prefix_len]['id']) in cached_round_ids:
   immutable_prefix_len+=1
  round_tokens=[];prefix_hashes=[];cov_cfg_hash=None;run_keys_by_name={};cached_coverages={};loaded_ckpts={}
  if cache_path and rounds and not c.get('_disable_round_cache'):
   round_tokens,prefix_hashes=build_round_tokens_and_prefixes(rounds,meta['spans'],round_fingerprints,samples_mv=columns['samples'])
   cov_cfg_hash=coverage_config_hash(c)
   aux_sig=aux_folder_signature(c.get('strategy_folder'))
   run_keys_by_name={p['name']:strategy_run_key(cache_db_key,c,p,round_tokens[0],aux_sig) for p in c['profiles']}
   cached_coverages=load_cached_coverages(cache_path,cache_db_key,cov_cfg_hash,rounds,round_tokens)
   loaded_ckpts=load_strategy_checkpoints(cache_path,cache_db_key,run_keys_by_name,prefix_hashes,len(rounds),cached_coverages)
  checkpoint()
  done_profiles=[];active_profiles=[];done_live_rows=[]
  results={};cash={};risk_events={};new_snapshots={}
  for p in c['profiles']:
   pname=p['name']
   ck=loaded_ckpts.get(pname)
   if ck is not None and int(ck['resume_idx'])==len(rounds):
    done_profiles.append(p)
    results[pname]=[dict(t) for t in ck['results']]
    cash[pname]=float(ck['cash'])
    risk_events[pname]=copy.deepcopy(ck['risk_event'])
    done_live_rows.append(_build_live_rank_row(pname,ck['live_stats'],ck['risk_event'],{},len(rounds),len(rounds)))
   else:
    active_profiles.append(p)
  if not active_profiles:
   db.close()
   coverage=[cached_coverages[i] for i in range(len(rounds))]
   progress('命中策略缓存：全部 %d 个策略已完成（0 局需重算）'%len(done_profiles))
   if on_live_update and done_live_rows:on_live_update(done_live_rows,len(rounds),len(rounds),1)
  else:
   active_cfg=dict(c,profiles=active_profiles)
   workers=_backtest_workers(active_cfg,len(rounds))
   active_initial={p['name']:loaded_ckpts[p['name']] for p in active_profiles if p['name'] in loaded_ckpts}
   if done_profiles or active_initial:
    resumed_cnt=len(active_initial);done_cnt=len(done_profiles);fresh_cnt=len(active_profiles)-resumed_cnt
    preparing('策略缓存命中 %d 完成 / %d 续跑 / %d 新算'%(done_cnt,resumed_cnt,fresh_cnt))
   if workers>1:
    db.close()
    coverage,res_a,cash_a,risk_a,new_snapshots=_run_parallel(active_cfg,columns,meta,rounds,workers,control,checkpoint,progress,preparing,on_live_update,cache_info=(cache_path,cache_db_key,cached_round_ids,cached_coverages,immutable_prefix_len),initial_states=active_initial,done_live_rows=done_live_rows)
    results.update(res_a);cash.update(cash_a);risk_events.update(risk_a)
   else:
    cache_db=open_cache_ro(cache_path) if cache_path else None
    try:
     h=History(db,c,(columns,meta),cache_db=cache_db,cache_db_key=cache_db_key,cached_round_ids=cached_round_ids)
     if control and 'callbacks' in control:h.signals,h.exits,h.sizers=control['callbacks']
     preparing('已载入 %d 局，正在检查首局盘口'%len(rounds))
     def _ser_prog(done_n,tot_n,inc):
      progress('已分析 %s / %s 局'%(done_n,tot_n))
     def _ser_live(rows,done_n,tot_n):
      if on_live_update:on_live_update(list(rows)+done_live_rows,done_n,tot_n,1)
     coverage,res_a,cash_a,risk_a,new_snapshots=_simulate_round_loop(h,rounds,active_cfg,active_profiles,checkpoint,_ser_prog,_ser_live,initial_states=active_initial,cached_coverages=cached_coverages,snapshot_prefix_len=immutable_prefix_len)
     results.update(res_a);cash.update(cash_a);risk_events.update(risk_a)
     del h
    finally:
     if cache_db is not None:cache_db.close()
  if cache_path and rounds and not c.get('_disable_round_cache'):
   save_cached_coverages(cache_path,cache_db_key,cov_cfg_hash,rounds,round_tokens,cached_round_ids,coverage)
   save_strategy_checkpoints(cache_path,cache_db_key,run_keys_by_name,prefix_hashes,immutable_prefix_len,new_snapshots)
  del columns,meta
 finally:
  db.close()
 checkpoint()
 # Results follow the selected database, never the program's location.
 stamp=datetime.now().strftime('%Y%m%d_%H%M%S_%f');parent=Path(c.get('_isolated_report_root') or path.resolve().parent/'simulation_results');parent.mkdir(parents=True,exist_ok=True)
 out=parent/('.partial_'+stamp);out.mkdir()
 if control is not None:control['partial']=str(out)
 summary=[];alltrades=[];starts={row['id']:int(row['start']) for row in rounds}
 for p in c['profiles']:
  checkpoint()
  xs=results[p['name']];valid=[r for r in xs if r['status'] in ('closed','closed_with_gap')];uncertain=[r for r in xs if r['status'] in ('unresolved','closed_with_gap')]
  pnls=[r['pnl'] for r in valid];equity=peak=c['initial_cash'];drawdown=0
  for v in pnls:equity+=v;peak=max(peak,equity);drawdown=max(drawdown,peak-equity)
  event=risk_events[p['name']]
  summary.append(dict(strategy=p['name'],fees_usdt=sum(float(t.get('fees_usdt') or 0.) for t in xs),risk_status='回撤熔断' if event else '正常',liquidation_day=event['day'] if event else '',liquidation_time=event['time'] if event else '',liquidation_round=event['round_id'] if event else '',liquidation_loss=event['loss'] if event else None,coverage_mode=c.get('coverage_mode','strict'),strict_complete_rounds=sum(x['strict_complete'] for x in coverage),window_complete_rounds=sum(x['window_complete'] for x in coverage),eligible_complete_rounds=sum(x['complete'] for x in coverage),excluded_incomplete_rounds=sum(not x['complete'] for x in coverage),known_net_profit=sum(pnls) if any(x['complete'] for x in coverage) else None,closed_rounds=len(valid),winning_rounds=sum(v>0 for v in pnls),
   losing_rounds=sum(v<0 for v in pnls),win_rate=sum(v>0 for v in pnls)/len(pnls) if pnls else None,
   average_pnl=sum(pnls)/len(pnls) if pnls else None,max_loss=min(pnls) if pnls else None,max_realized_drawdown=drawdown,
   uncertain_rounds=len(uncertain),uncertain_gross_cost=sum(t['cost'] for t in uncertain),no_entry_rounds=sum(t['status']=='no_entry' for t in xs),
   conservative_available_cash=cash[p['name']],complete_profit_available=bool(valid) and not uncertain))
  bundled={}
  for r in xs:
   checkpoint()
   trace=r.pop('trace',[])
   if trace:
    bundled[str(starts[r['round_id']])]=trace
   alltrades.append(r)
  if bundled:
   safe=''.join(ch for ch in p['name'] if ch.isalnum() or ch in '_-')
   folder=out/'traces';folder.mkdir(exist_ok=True)
   (folder/(safe+'.json')).write_text(json.dumps(bundled,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
 checkpoint()
 write_csv(out/'summary.csv',summary,list(summary[0]))
 write_csv(out/'round_coverage.csv',coverage,['round_id','start','complete','strict_complete','window_complete','recorded_seconds','imputed_seconds','missing_seconds','reason'])
 fields=['strategy','round_id','start','status','reason','entry_time','exit_time','side','cost','returned','pnl','flipped','entry_reference','entry_distance','entry_impulse','entry_speed','entry_ask','entry_bid','fees_usdt','data_gap_time','data_gap_reason']
 write_csv(out/'trades.csv',alltrades,fields)
 (out/'parameters.json').write_text(json.dumps(c,ensure_ascii=False,indent=2),encoding='utf-8')
 checkpoint()
 # The GUI publishes only after it receives the result and checks for late cancellation.
 if control is not None and control.get('defer_publish'):
  control['daily_counts']=daily_coverage_counts(coverage)
  return summary,out
 final=parent/stamp;out.replace(final);out=final
 if control is not None:
  control['partial']=None
  control['daily_counts']=daily_coverage_counts(coverage)
 # Keep the last successfully completed report only.  Timestamp validation keeps
 # unrelated user folders under simulation_results outside the cleanup scope.
 cleanup_errors=[]
 for old in out.parent.iterdir():
  checkpoint()
  if old==out or not old.is_dir():continue
  try:datetime.strptime(old.name,'%Y%m%d_%H%M%S_%f')
  except ValueError:continue
  try:shutil.rmtree(old)
  except OSError as error:cleanup_errors.append(old.name+': '+str(error))
 if cleanup_errors:progress('旧汇总清理失败：'+'；'.join(cleanup_errors))
 # Reports are displayed inside the desktop application; CSV/JSON remain optional audit files.
 checkpoint()
 progress('完成：'+str(out));return summary,out


def load_config():
 if not CONFIG.exists():
  fresh=dict(DEFAULTS,profiles=[])
  CONFIG.write_text(json.dumps(fresh,ensure_ascii=False,indent=2),encoding='utf-8')
 settings=json.loads(CONFIG.read_text(encoding='utf-8'));settings['coverage_mode']='window'
 for key in ('database','strategy_folder','safety_folder','safety_policy_file','safety_policy_path','last_data_dir','last_strategy_dir','last_safety_dir'):
  settings.setdefault(key,'')
 settings.setdefault('profiles',[])
 return settings


def selftest():
 # Financial arithmetic and synthetic end-to-end database, no external connection.
 import numpy as np
 from scipy import interpolate, linalg, ndimage, optimize, signal as scipy_signal, stats
 xs=np.asarray([1.,2.,3.,4.,5.])
 assert abs(float(np.mean(xs))-3.)<1e-12
 assert abs(float(stats.norm.cdf(0.))-0.5)<1e-12
 assert len(scipy_signal.savgol_filter(xs,3,1))==5
 assert abs(float(optimize.minimize_scalar(lambda x:(x-2.)**2).x)-2.)<1e-5
 assert abs(float(interpolate.interp1d([0.,1.],[0.,2.])(.5))-1.)<1e-12
 assert abs(float(linalg.norm([3.,4.]))-5.)<1e-12
 assert len(ndimage.gaussian_filter1d(xs,1.))==5
 gap_view=PriceSeriesView([0,1000,10000,11000],[1.,2.,3.,4.],11000)
 assert gap_view.values(60)==[3.,4.] and gap_view.at(11) is None and gap_view.continuous_seconds==1.
 assert abs(buy([(.5,10),(.6,100)],11,200)-19.666666666666668)<1e-9
 assert buy([(.5,1)],10,0) is None
 assert sell([(.5,1)],10,0) is None
 assert abs(sell([(.7,10),(.6,100)],19.666666666666668,200)-12.662666666666667)<1e-9
 # Received-time gating and slippage limit helpers.
 gated=PriceSeriesView([1000,2000],[10.,20.],2500,available_ms=[1000,3000])
 assert gated.current==10. and gated.at(0)==10.
 gated_after=PriceSeriesView([1000,2000],[10.,20.],3000,available_ms=[1000,3000])
 assert gated_after.current==20.
 lim_b=buy_limit_price(0.50,100)
 assert abs(lim_b-0.50/0.99)<1e-9 and len(filter_buy_levels([(0.50,10),(0.51,10)],lim_b))==1
 lim_s=sell_limit_price(0.50,100)
 assert abs(lim_s-0.50*0.99)<1e-9 and len(filter_sell_levels([(0.50,10),(0.49,10)],lim_s))==1
 def_b=buy_limit_price(0.50);def_s=sell_limit_price(0.50)
 assert def_b>=0.51 and len(filter_buy_levels([(0.51,10),(0.52,10)],def_b))==1
 assert def_s<=0.49 and len(filter_sell_levels([(0.49,10),(0.48,10)],def_s))==1
 with tempfile.TemporaryDirectory() as tmp:
  path=Path(tmp)/'synthetic.sqlite';db=sqlite3.connect(path)
  db.executescript('''CREATE TABLE samples(ts REAL,sample_ms REAL,round_id TEXT,market_id REAL,target_price REAL,reference_price REAL,reference_event_ms REAL,reference_recv_ms REAL,book_connected REAL);
CREATE TABLE rounds(id TEXT,start REAL,end REAL,market_id INTEGER,target REAL,final REAL,provider TEXT,yes_name TEXT,raw TEXT);
CREATE TABLE frames(id INTEGER PRIMARY KEY,recv_ms INTEGER,topic TEXT,market_id INTEGER,payload BLOB);
CREATE TABLE stream_events(id INTEGER PRIMARY KEY,recv_ms INTEGER,stream TEXT,connected INTEGER);
CREATE TABLE fee_history(id INTEGER PRIMARY KEY,recv_ms INTEGER,market_id INTEGER,fee_bps REAL);''')
  raw=json.dumps({'markets':[{'id':1,'decimalPrecision':3}]})
  db.execute('INSERT INTO rounds VALUES(?,?,?,?,?,?,?,?,?)',('synthetic',1000,1300,1,100,150,'CHAINLINK','Up',raw))
  db.execute("INSERT INTO stream_events VALUES(1,1,'prediction',1)")
  db.execute('INSERT INTO fee_history VALUES(1,1,1,0)')
  for t in range(980,1300):
   ms=t*1000+10;price=100+(t-1000)*2
   db.execute('INSERT INTO samples VALUES(?,?,?,?,?,?,?,?,?)',(t,ms,'synthetic' if t>=1000 else 'previous',1,100,price,t*1000,t*1000,1))
   if t>=1000:
    bid=.50 if t<1020 else .60;data={'data':{'marketId':1,'asks':[[bid+.01,100]],'bids':[[bid,100]]}}
    db.execute('INSERT INTO frames(recv_ms,topic,market_id,payload) VALUES(?,?,?,?)',(ms-1,'predictOrderbook/1',1,zlib.compress(json.dumps(data).encode())))
  db.commit();db.close()
  c=copy.deepcopy(DEFAULTS);c.update(database=str(path),output=str(Path(tmp)/'out'),latency_ms=0,coverage_mode='strict',_cache_path=str(Path(tmp)/'test_cache.sqlite'),_cache_min_age_seconds=0)
  p=c['profiles'][4];p.update(name='test',entry_start=10,entry_end=15,lookback=5,min_speed=1,min_impulse=5,min_distance=5,max_entry_ask=.8,tp=.2)
  c['profiles']=[p];c.update(_range_start_ms=1000000,_range_end_ms=1300000)
  summaries,out=run_backtest(c)
  assert summaries[0]['closed_rounds']==1 and summaries[0]['known_net_profit']>.2
  assert (out/'summary.csv').exists()
  # Missing future samples must not be treated as an executable book.
  ro=sqlite3.connect(path);ro.row_factory=sqlite3.Row;h=History(ro,c);r=dict(ro.execute('SELECT * FROM rounds').fetchone());h.load_round(r)
  assert h.book(1300000)[0] is None
  assert h.ref(1009000)==116 # excludes the 1009s+10ms sample
  assert h.book(1019999)[0]['bids'][0][0]==.5 # future .60 bid not visible
  assert h.fee(1,0) is None # no future fee rate
  assert complete_round(h,r)['complete']
  saved=h.by_round[r['id']]
  h.by_round={r['id']:saved[1:]}
  skipped=complete_round(h,r)
  assert not skipped['complete'] and skipped['missing_seconds']==1
  h.by_round[r['id']]=saved
  saved_row=saved[10];saved[10]=saved_row[:_S_TGT]+(None,)+saved_row[_S_TGT+1:]
  assert not complete_round(h,r)['complete']
  saved[10]=saved_row
  assert signal(h,{'_ms':1010000+STRATEGY_TICK_OFFSET_MS,'target_price':None},p)[0] is None
  # A failed observation during active monitoring matters. A closed market
  # or unavailable depth is an execution constraint, not a recording gap.
  mark_ms=1016000+STRATEGY_TICK_OFFSET_MS
  for why in ('missing_book','market_not_open'):
   h._book_res_cache[mark_ms]=(None,why)
   checked=simulate_round(h,r,p,c,100)
   if why=='missing_book':
    assert checked['status']=='closed_with_gap' and checked['data_gap_reason']==why and checked['data_gap_time']==local(mark_ms/1000)
   else:assert checked['status']=='closed' and not checked.get('data_gap_reason')
  h._book_res_cache.pop(mark_ms)
  incomplete=dict(r,final=None)
  assert not complete_round(h,incomplete)['complete']
  hold=copy.deepcopy(p);hold['tp']=100
  timed=simulate_round(h,r,hold,c,100)
  assert timed['status']=='closed' and timed['reason']=='time_exit'
  stop=copy.deepcopy(p);stop['stop_loss']=.001
  stopped=simulate_round(h,r,stop,c,100)
  assert stopped['reason']=='stop_loss' and stopped['pnl']<0
  late=copy.deepcopy(DEFAULTS['profiles'][5])
  settled=simulate_round(h,r,late,c,100)
  assert settled['reason']=='settlement' and settled['pnl']>0
  ro.close()
  # Reproduce the uploaded report: 300 rows but a missing opening target.
  edit=sqlite3.connect(path);edit.execute('UPDATE samples SET target_price=NULL WHERE ts=1000');edit.commit();edit.close()
  strict=copy.deepcopy(c);strict['coverage_mode']='strict'
  totals,strict_out=run_backtest(strict)
  assert totals[0]['eligible_complete_rounds']==0 and totals[0]['window_complete_rounds']==1
  assert totals[0]['known_net_profit'] is None
  assert not (strict_out/'report.html').exists()
  window=copy.deepcopy(c);window['coverage_mode']='window'
  report_control=dict(cancel=threading.Event(),pause=threading.Event())
  totals,window_out=run_backtest(window,control=report_control)
  assert list(report_control['daily_counts'].values())==[[1,1,0,1]]
  assert totals[0]['eligible_complete_rounds']==1 and totals[0]['strict_complete_rounds']==0 and totals[0]['closed_rounds']==1
  assert totals[0]['uncertain_rounds']==0
  with (window_out/'trades.csv').open(encoding='utf-8-sig',newline='') as f:
   first=next(csv.DictReader(f))
   assert first['status']=='closed' and not first['data_gap_reason'] and not first['data_gap_time']
  # A one-second recorder hole is filled only in History memory. The source
  # SQLite row count stays unchanged and the report exposes the imputed second.
  edit=sqlite3.connect(path);edit.execute("UPDATE samples SET target_price=100 WHERE ts=1000");edit.execute("DELETE FROM samples WHERE round_id='synthetic' AND ts=1100");edit.commit();edit.close()
  ro=sqlite3.connect(path);ro.row_factory=sqlite3.Row;h=History(ro,window);r=dict(ro.execute('SELECT * FROM rounds').fetchone());h.load_round(r)
  imputed=complete_round(h,r)
  columns,meta=prepare_history(ro,window,MAX_IMPUTED_SAMPLE_SECONDS,lambda:None,lambda message:None)
  with share_columns(columns,lambda:None) as descriptor:
   mapped=attach_columns(descriptor)
   assert all(column.readonly for column in mapped.values())
   assert 'ref_available_ms' in mapped and 'spot_available_ms' in mapped
   shared=History(ro,window,(mapped,meta));shared.load_round(r)
   assert shared.ref_available_ms is not None and shared.spot_available_ms is not None
   assert shared.by_round[r['id']]==h.by_round[r['id']]
   assert complete_round(shared,r)==imputed
   del shared,mapped
  assert imputed['window_complete'] and imputed['imputed_seconds']==1 and imputed['recorded_seconds']==299
  assert ro.execute("SELECT COUNT(*) FROM samples WHERE round_id='synthetic'").fetchone()[0]==299
  ro.close()
 # Verify slippage_limit_cancelled and no same-round retry when allow_reentry is False.
 with tempfile.TemporaryDirectory() as tmp2:
  p2=Path(tmp2)/'slip.sqlite';db2=sqlite3.connect(p2)
  db2.executescript('''CREATE TABLE samples(ts REAL,sample_ms REAL,round_id TEXT,market_id REAL,target_price REAL,reference_price REAL,reference_event_ms REAL,reference_recv_ms REAL,book_connected REAL);
CREATE TABLE rounds(id TEXT,start REAL,end REAL,market_id INTEGER,target REAL,final REAL,provider TEXT,yes_name TEXT,raw TEXT);
CREATE TABLE frames(id INTEGER PRIMARY KEY,recv_ms INTEGER,topic TEXT,market_id INTEGER,payload BLOB);
CREATE TABLE stream_events(id INTEGER PRIMARY KEY,recv_ms INTEGER,stream TEXT,connected INTEGER);
CREATE TABLE fee_history(id INTEGER PRIMARY KEY,recv_ms INTEGER,market_id INTEGER,fee_bps REAL);''')
  raw2=json.dumps({'markets':[{'id':1,'decimalPrecision':3}]})
  db2.execute('INSERT INTO rounds VALUES(?,?,?,?,?,?,?,?,?)',('slip',1000,1300,1,100,150,'CHAINLINK','Up',raw2))
  db2.execute("INSERT INTO stream_events VALUES(1,1,'prediction',1)")
  db2.execute('INSERT INTO fee_history VALUES(1,1,1,0)')
  for t in range(980,1300):
   ms=t*1000+10;price=100+(t-1000)*2
   db2.execute('INSERT INTO samples VALUES(?,?,?,?,?,?,?,?,?)',(t,ms,'slip' if t>=1000 else 'previous',1,100,price,t*1000,t*1000,1))
   if t>=1000:
    ask=0.50 if t<1011 else 0.60
    data={'data':{'marketId':1,'asks':[[ask,100]],'bids':[[0.49,100]]}}
    db2.execute('INSERT INTO frames(recv_ms,topic,market_id,payload) VALUES(?,?,?,?)',(ms-1,'predictOrderbook/1',1,zlib.compress(json.dumps(data).encode())))
  db2.commit();db2.close()
  c2=copy.deepcopy(DEFAULTS);c2.update(database=str(p2),output=str(Path(tmp2)/'out'),latency_ms=1000,slippage_bps=100,coverage_mode='strict')
  pr2=copy.deepcopy(c2['profiles'][4]);pr2.update(name='slip_test',entry_start=10,entry_end=15,lookback=5,min_speed=1,min_impulse=5,min_distance=5,max_entry_ask=.8,tp=.2,allow_reentry=False)
  c2['profiles']=[pr2];c2.update(_range_start_ms=1000000,_range_end_ms=1300000)
  ro2=sqlite3.connect(p2);ro2.row_factory=sqlite3.Row;h2=History(ro2,c2);r2=dict(ro2.execute('SELECT * FROM rounds').fetchone());h2.load_round(r2)
  res2=simulate_round(h2,r2,pr2,c2,100.0)
  assert res2['status']=='no_entry' and res2['reason']=='slippage_limit_cancelled'
  ro2.close()
 # Verify sidecar round cache equivalence: uncached vs cold cache vs warm cache.
 with tempfile.TemporaryDirectory() as tmp3:
  p3=Path(tmp3)/'cache_eq.sqlite';db3=sqlite3.connect(p3)
  db3.executescript('''CREATE TABLE samples(ts REAL,sample_ms REAL,round_id TEXT,market_id REAL,target_price REAL,reference_price REAL,reference_event_ms REAL,reference_recv_ms REAL,book_connected REAL);
CREATE TABLE rounds(id TEXT,start REAL,end REAL,market_id INTEGER,target REAL,final REAL,provider TEXT,yes_name TEXT,raw TEXT);
CREATE TABLE frames(id INTEGER PRIMARY KEY,recv_ms INTEGER,topic TEXT,market_id INTEGER,payload BLOB);
CREATE TABLE stream_events(id INTEGER PRIMARY KEY,recv_ms INTEGER,stream TEXT,connected INTEGER);
CREATE TABLE fee_history(id INTEGER PRIMARY KEY,recv_ms INTEGER,market_id INTEGER,fee_bps REAL);''')
  db3.execute("INSERT INTO stream_events VALUES(1,1,'prediction',1)")
  rounds_spec=[('r_up',1000,1300,10,100.0,150.0,'Up'),('r_dn',1300,1600,11,150.0,120.0,'Down')]
  for rid,st,en,mid,tgt,fin,yn in rounds_spec:
   raw3=json.dumps({'markets':[{'id':mid,'decimalPrecision':3}]})
   db3.execute('INSERT INTO rounds VALUES(?,?,?,?,?,?,?,?,?)',(rid,st,en,mid,tgt,fin,'CHAINLINK',yn,raw3))
   db3.execute('INSERT INTO fee_history VALUES(?,?,?,?)',(mid,1,mid,150))
  for t in range(980,1600):
   ms=t*1000+10;price=100.0+(t-1000)*0.5 if t<1300 else 150.0-(t-1300)*0.5
   rid='previous' if t<1000 else ('r_up' if t<1300 else 'r_dn')
   mid=10 if t<1300 else 11
   tgt=100.0 if t<1300 else 150.0
   db3.execute('INSERT INTO samples VALUES(?,?,?,?,?,?,?,?,?)',(t,ms,rid,mid,tgt,price,t*1000,t*1000,1))
   if t>=1000:
    if t==1005:
     asks=[[0.52,20.0],[0.50,1.0],[0.51,50.0]];bids=[[0.48,1.0],[0.49,0.5],[1.0,2.0]]
    elif t<1025 or (1300<=t<1325):
     asks=[[0.53,100.0],[0.51,1.0],[0.52,50.0]];bids=[[0.49,1.0],[0.48,50.0],[0.50,0.5]]
    else:
     asks=[[0.62,100.0],[0.61,50.0]];bids=[[0.60,100.0],[0.59,100.0]]
    data={'data':{'marketId':mid,'orderCount':t%10,'asks':asks,'bids':bids}}
    db3.execute('INSERT INTO frames(recv_ms,topic,market_id,payload) VALUES(?,?,?,?)',(ms-1,'predictOrderbook/'+str(mid),mid,zlib.compress(json.dumps(data).encode())))
    if t in (1002,1003):
     st_val='MATCHING_NOT_ENABLED' if t==1002 else 'OPEN'
     db3.execute('INSERT INTO frames(recv_ms,topic,market_id,payload) VALUES(?,?,?,?)',(ms-2,'predictTradingStatus/'+str(mid),mid,zlib.compress(json.dumps({'data':{'tradingStatus':st_val}}).encode())))
  db3.commit();db3.close()
  cache_eq_path=str(Path(tmp3)/'sidecar_cache.sqlite')
  peq=copy.deepcopy(DEFAULTS['profiles'][4]);peq.update(name='eq_test',entry_start=10,entry_end=20,lookback=5,trend_lookback=10,min_speed=0.1,min_impulse=1,min_distance=1,max_entry_ask=.8,tp=.15,stake=3.0)
  STRATEGY_SIGNALS['eq_test']=lambda ctx:(ctx['book'].order_flow_imbalance('up',10),ctx['book'].snapshots(5),'up')[2]
  try:
   ceq_base=copy.deepcopy(DEFAULTS);ceq_base.update(database=str(p3),output=str(Path(tmp3)/'out_uncached'),_isolated_report_root=str(Path(tmp3)/'rep_u'),latency_ms=0,coverage_mode='window',profiles=[peq],_range_start_ms=1000000,_range_end_ms=1600000,_disable_round_cache=True)
   sum_u,out_u=run_backtest(ceq_base)
   assert sum_u[0]['closed_rounds']>=1 and (out_u/'traces'/'eq_test.json').is_file()
   ceq_cold=copy.deepcopy(ceq_base);ceq_cold.update(output=str(Path(tmp3)/'out_cold'),_isolated_report_root=str(Path(tmp3)/'rep_c'),_disable_round_cache=False,_cache_path=cache_eq_path,_cache_min_age_seconds=0)
   sum_c,out_c=run_backtest(ceq_cold)
   ceq_warm=copy.deepcopy(ceq_base);ceq_warm.update(output=str(Path(tmp3)/'out_warm'),_isolated_report_root=str(Path(tmp3)/'rep_w'),_disable_round_cache=False,_cache_path=cache_eq_path,_cache_min_age_seconds=0)
   sum_w,out_w=run_backtest(ceq_warm)
   for fn in ('summary.csv','trades.csv','round_coverage.csv'):
    assert (out_u/fn).read_text(encoding='utf-8-sig')==(out_c/fn).read_text(encoding='utf-8-sig'),fn+' cold mismatch'
    assert (out_u/fn).read_text(encoding='utf-8-sig')==(out_w/fn).read_text(encoding='utf-8-sig'),fn+' warm mismatch'
   assert (out_u/'traces'/'eq_test.json').read_text(encoding='utf-8')==(out_c/'traces'/'eq_test.json').read_text(encoding='utf-8')
   assert (out_u/'traces'/'eq_test.json').read_text(encoding='utf-8')==(out_w/'traces'/'eq_test.json').read_text(encoding='utf-8')
   ro3=sqlite3.connect(p3);ro3.row_factory=sqlite3.Row
   cdb=open_cache_ro(cache_eq_path)
   h_u=History(ro3,ceq_base);h_c=History(ro3,ceq_cold,cache_db=cdb,cache_db_key=db_key_for(p3),cached_round_ids={'r_up','r_dn'})
   for r3 in ro3.execute('SELECT * FROM rounds ORDER BY start').fetchall():
    r3=dict(r3);r3['_precision']=3;r3['_speed_bump_ms']=0
    h_u.load_round(r3);h_c.load_round(r3)
    for probe_ms in (int(r3['start']*1000+5010),int(r3['start']*1000+10500),int(r3['start']*1000+15500)):
     bu,_=h_u.book(probe_ms);bc,_=h_c.book(probe_ms)
     assert h_u.market_features_for(bu)==h_c.market_features_for(bc)
     assert abs(h_u.book_view(probe_ms).order_flow_imbalance('up',10)-h_c.book_view(probe_ms).order_flow_imbalance('up',10))<1e-12
     assert h_u.levels(bu,'up',True)==h_c.levels(bc,'up',True)
     assert h_u.levels(bu,'down',False)==h_c.levels(bc,'down',False)
   cdb.close();ro3.close()
  finally:
   STRATEGY_SIGNALS.pop('eq_test',None)
 # Verify strategy-level incremental checkpoint resume, single-latest retention, and invalidation.
 with tempfile.TemporaryDirectory() as tmp4:
  p4=Path(tmp4)/'inc_ckpt.sqlite';db4=sqlite3.connect(p4)
  db4.executescript('''CREATE TABLE samples(ts REAL,sample_ms REAL,round_id TEXT,market_id REAL,target_price REAL,reference_price REAL,reference_event_ms REAL,reference_recv_ms REAL,book_connected REAL);
CREATE TABLE rounds(id TEXT,start REAL,end REAL,market_id INTEGER,target REAL,final REAL,provider TEXT,yes_name TEXT,raw TEXT);
CREATE TABLE frames(id INTEGER PRIMARY KEY,recv_ms INTEGER,topic TEXT,market_id INTEGER,payload BLOB);
CREATE TABLE stream_events(id INTEGER PRIMARY KEY,recv_ms INTEGER,stream TEXT,connected INTEGER);
CREATE TABLE fee_history(id INTEGER PRIMARY KEY,recv_ms INTEGER,market_id INTEGER,fee_bps REAL);''')
  db4.execute("INSERT INTO stream_events VALUES(1,1,'prediction',1)")
  for idx in range(4):
   st=1000+idx*300;en=st+300;mid=20+idx;rid=f'r{idx+1}'
   db4.execute('INSERT INTO rounds VALUES(?,?,?,?,?,?,?,?,?)',(rid,st,en,mid,100.0,150.0,'CHAINLINK','Up',json.dumps({'markets':[{'id':mid,'decimalPrecision':3}]})))
   db4.execute('INSERT INTO fee_history VALUES(?,?,?,?)',(mid,1,mid,100))
  for t in range(980,2200):
   ms=t*1000+10;idx=(t-1000)//300 if t>=1000 else -1
   rid='previous' if idx<0 else f'r{idx+1}';mid=20 if idx<0 else 20+idx
   price=100.0+(t-(1000+max(0,idx)*300))*0.5
   db4.execute('INSERT INTO samples VALUES(?,?,?,?,?,?,?,?,?)',(t,ms,rid,mid,100.0,price,t*1000,t*1000,1))
   if t>=1000:
    loc=t-(1000+idx*300)
    asks=[[0.51,100.0]] if loc<25 else [[0.62,100.0]]
    bids=[[0.50,100.0]] if loc<25 else [[0.60,100.0]]
    db4.execute('INSERT INTO frames(recv_ms,topic,market_id,payload) VALUES(?,?,?,?)',(ms-1,'predictOrderbook/'+str(mid),mid,zlib.compress(json.dumps({'data':{'marketId':mid,'orderCount':1,'asks':asks,'bids':bids}}).encode())))
  db4.commit();db4.close()
  cache4=str(Path(tmp4)/'inc_cache.sqlite')
  def _make_prof(nm,stake):
   pr=copy.deepcopy(DEFAULTS['profiles'][4])
   pr.update(name=nm,entry_start=10,entry_end=20,lookback=5,trend_lookback=10,min_speed=0.1,min_impulse=1,min_distance=1,max_entry_ask=.8,tp=.15,stake=stake)
   return pr
  s_keep=_make_prof('inc_keep',2.0);s_old=_make_prof('inc_old',2.5);s_new=_make_prof('inc_new',3.0)
  def _sig_session(ctx):
   sess=ctx['state']['session'];rid=ctx['round']['id']
   if sess.get('_last_r')!=rid:
    sess['_last_r']=rid;sess['seen']=sess.get('seen',0)+1
   return 'up' if sess['seen']%2==1 else 'down'
  STRATEGY_SIGNALS['inc_keep']=_sig_session
  STRATEGY_SIGNALS['inc_old']=lambda ctx:'up'
  STRATEGY_SIGNALS['inc_new']=lambda ctx:'up'
  try:
   # Run 1: r1..r2 with [inc_keep, inc_old]
   c4_1=copy.deepcopy(DEFAULTS);c4_1.update(database=str(p4),_isolated_report_root=str(Path(tmp4)/'rep1'),latency_ms=0,coverage_mode='strict',profiles=[s_keep,s_old],_range_start_ms=1000000,_range_end_ms=1600000,_cache_path=cache4,_cache_min_age_seconds=0)
   run_backtest(c4_1)
   # Run 2: r1..r4 with [inc_keep, inc_new] -> inc_keep resumes from prefix_len=2
   c4_2=copy.deepcopy(DEFAULTS);c4_2.update(database=str(p4),_isolated_report_root=str(Path(tmp4)/'rep2'),latency_ms=0,coverage_mode='strict',profiles=[s_keep,s_new],_range_start_ms=1000000,_range_end_ms=2200000,_cache_path=cache4,_cache_min_age_seconds=0)
   _,out_r2=run_backtest(c4_2)
   # Run 3: r1..r4 from scratch (cache disabled)
   c4_3=copy.deepcopy(c4_2);c4_3.update(_isolated_report_root=str(Path(tmp4)/'rep3'),_disable_round_cache=True)
   _,out_r3=run_backtest(c4_3)
   # Run 4: 100% cache hit re-run of Run 2
   c4_4=copy.deepcopy(c4_2);c4_4.update(_isolated_report_root=str(Path(tmp4)/'rep4'))
   hit_msgs=[]
   _,out_r4=run_backtest(c4_4,progress=hit_msgs.append)
   assert any('命中策略缓存：全部 2 个策略已完成' in m for m in hit_msgs)
   for fn in ('summary.csv','trades.csv','round_coverage.csv'):
    assert (out_r2/fn).read_text(encoding='utf-8-sig')==(out_r3/fn).read_text(encoding='utf-8-sig'),fn+' inc mismatch'
    assert (out_r2/fn).read_text(encoding='utf-8-sig')==(out_r4/fn).read_text(encoding='utf-8-sig'),fn+' hit mismatch'
   for nm in ('inc_keep','inc_new'):
    assert (out_r2/'traces'/(nm+'.json')).read_text(encoding='utf-8')==(out_r3/'traces'/(nm+'.json')).read_text(encoding='utf-8')
    assert (out_r2/'traces'/(nm+'.json')).read_text(encoding='utf-8')==(out_r4/'traces'/(nm+'.json')).read_text(encoding='utf-8')
   # Verify single-latest retention: strictly 1 row per strategy!
   ck_conn=sqlite3.connect(cache4)
   assert ck_conn.execute("SELECT COUNT(*), MAX(prefix_len) FROM strategy_checkpoints WHERE strategy_name='inc_keep'").fetchone()==(1,4)
   ck_conn.close()
   # Run 5: changing slippage_bps invalidates and overwrites in-place (still 1 row!)
   c4_5=copy.deepcopy(c4_2);c4_5.update(_isolated_report_root=str(Path(tmp4)/'rep5'),slippage_bps=500)
   inv_msgs=[]
   _,out_r5=run_backtest(c4_5,progress=inv_msgs.append)
   assert not any('命中策略缓存' in m for m in inv_msgs)
   ck_conn=sqlite3.connect(cache4)
   assert ck_conn.execute("SELECT COUNT(*), MAX(prefix_len) FROM strategy_checkpoints WHERE strategy_name='inc_keep'").fetchone()==(1,4)
   ck_conn.close()
  finally:
   for k in ('inc_keep','inc_old','inc_new'):STRATEGY_SIGNALS.pop(k,None)
  # Test 3-layer risk control: 2 consecutive losses (2h expiration reset) -> shadow pause
  # (engine runs virtual trade without touching real PnL; 1 virtual win auto-resumes),
  # and peak drawdown >= 10U -> hard halt requiring manual reset.
  # First check 2h gap resets streak:
  trk_gap=BUILTIN_SAFETY.new_risk_tracker(0.0)
  gl={'consecutive_loss_limit':4,'loss_streak_reset_minutes':120,'shadow_recovery_wins':1,'max_peak_drawdown_usdt':30.0}
  BUILTIN_SAFETY.update_risk_tracker(trk_gap,-1.0,1000,gl)
  BUILTIN_SAFETY.update_risk_tracker(trk_gap,-1.0,2000,gl)
  BUILTIN_SAFETY.update_risk_tracker(trk_gap,-1.0,2000+121*60*1000,gl)
  BUILTIN_SAFETY.update_risk_tracker(trk_gap,-1.0,2000+122*60*1000,gl)
  assert not trk_gap['shadow_pause'] and trk_gap['consecutive_losses']==2, trk_gap
  cd_limits={'max_order_usdt':5.0,'max_round_gross_usdt':5.0,'consecutive_loss_limit':2,'loss_streak_reset_minutes':120,'shadow_recovery_wins':1,'max_peak_drawdown_usdt':10.0,'allow_flip':True,'allow_reentry':True}
  cd_prof=_make_prof('cd_test',3.0)
  STRATEGY_SIGNALS['cd_test']=lambda ctx:dict(side='down',hold_to_settlement=True)
  try:
   with tempfile.TemporaryDirectory() as tmp5:
    cd_db=Path(tmp5)/'cd.sqlite'
    conn5=sqlite3.connect(cd_db)
    conn5.executescript('''CREATE TABLE samples(ts REAL,sample_ms REAL,round_id TEXT,market_id REAL,target_price REAL,reference_price REAL,reference_event_ms REAL,reference_recv_ms REAL,book_connected REAL);
CREATE TABLE rounds(id TEXT,start REAL,end REAL,market_id INTEGER,target REAL,final REAL,provider TEXT,yes_name TEXT,raw TEXT);
CREATE TABLE frames(id INTEGER PRIMARY KEY,recv_ms INTEGER,topic TEXT,market_id INTEGER,payload BLOB);
CREATE TABLE stream_events(id INTEGER PRIMARY KEY,recv_ms INTEGER,stream TEXT,connected INTEGER);
CREATE TABLE fee_history(id INTEGER PRIMARY KEY,recv_ms INTEGER,market_id INTEGER,fee_bps REAL);''')
    conn5.execute("INSERT INTO stream_events VALUES(1,1,'prediction',1)")
    # r0,r1: real losses (-3 each, dd=6 -> shadow_pause)
    # r2: virtual loss (stays shadow_pause)
    # r3: virtual win (shadow_recovered! auto-resumes)
    # r4,r5: real losses (-3 each, dd=12 >= 10 -> peak_drawdown_halted)
    # r6..r9: halted
    for idx in range(10):
     st=1000+idx*300;en=st+300;mid=50+idx;rid=f'cr{idx}'
     fin=50.0 if idx==3 else 150.0
     conn5.execute('INSERT INTO rounds VALUES(?,?,?,?,?,?,?,?,?)',(rid,st,en,mid,100.0,fin,'CHAINLINK','Up',json.dumps({'markets':[{'id':mid,'decimalPrecision':3}]})))
     conn5.execute('INSERT INTO fee_history VALUES(?,?,?,?)',(mid,1,mid,0))
    for t in range(980,4001):
     ms=t*1000+10;idx=(t-1000)//300 if t>=1000 else -1
     rid='previous' if idx<0 else f'cr{idx}';mid=50 if idx<0 else 50+idx
     loc=t-(1000+max(0,idx)*300)
     price=(100.0-loc*0.2) if idx==3 else (100.0+loc*0.2)
     conn5.execute('INSERT INTO samples VALUES(?,?,?,?,?,?,?,?,?)',(t,ms,rid,mid,100.0,price,t*1000,t*1000,1))
     if t>=1000 and idx<10:
      asks=[[0.50,100.0]];bids=[[0.49,100.0]]
      conn5.execute('INSERT INTO frames(recv_ms,topic,market_id,payload) VALUES(?,?,?,?)',(ms-1,'predictOrderbook/'+str(mid),mid,zlib.compress(json.dumps({'data':{'marketId':mid,'orderCount':1,'asks':asks,'bids':bids}}).encode())))
    conn5.commit();conn5.close()
    cd_cfg=dict(DEFAULTS,database=str(cd_db),output=str(Path(tmp5)/'out'),day='',coverage_mode='window',initial_cash=100.,latency_ms=0,signal_max_age_seconds=5,fee_bps_override=0,beijing_hours=[],slippage_bps=200,profiles=[cd_prof],_safety_limits=cd_limits,_safety_sha256='',_isolated_report_root=str(Path(tmp5)/'rep'),_disable_round_cache=True,_range_start_ms=1000000,_range_end_ms=4000000)
    cd_sums,cd_rep=run_backtest(cd_cfg)
    with (cd_rep/'trades.csv').open(encoding='utf-8-sig',newline='') as f:cd_rows=list(csv.DictReader(f))
    reasons_seq=[row['reason'] for row in cd_rows]
    assert len(cd_rows)==10, reasons_seq
    assert reasons_seq[2]=='safety:shadow_pause', reasons_seq
    assert reasons_seq[3]=='safety:shadow_recovered', reasons_seq
    assert cd_rows[4]['status']=='closed' and cd_rows[5]['status']=='closed', cd_rows[4:6]
    assert all(r=='safety:peak_drawdown_limit' for r in reasons_seq[6:]), reasons_seq
    assert cd_sums[0]['risk_status']=='回撤熔断', cd_sums[0]
    assert abs(cd_sums[0]['known_net_profit']-(-12.0))<1e-9, cd_sums[0]
    # Test switchable external safety policy files: timed cooldown, rolling window, unbounded cash, and cache key isolation.
    saved_safety_mod=SAFETY_MODULE
    try:
     # 1) Verify no hardcoded default paths & discover all preset policies from explicit folder
     assert DEFAULTS['database']=='' and DEFAULTS['strategy_folder']=='' and DEFAULTS['safety_folder']==''
     assert discover_safety_policies('')==[{'file':'','path':'','name':'内置默认 (safety.py)'}]
     assert _initial_dir_for('','') is None and _initial_dir_for(str(cd_db),'',is_file=True)==str(cd_db.parent)
     test_safety_dir=str(ROOT/'安全策略')
     test_strat_dir=str(ROOT/'有效策略')
     presets=discover_safety_policies(test_safety_dir)
     preset_files=[x for x in presets if x['file']]
     assert len(preset_files)>=6, presets
     hashes=[]
     for item in preset_files:
      tmp_s=dict(DEFAULTS)
      load_safety(test_strat_dir,tmp_s,safety_file=item['path'])
      hashes.append(tmp_s['_safety_sha256'])
     assert len(set(hashes))==len(preset_files), 'duplicate safety policy hashes'
     # 2) Cache key isolation between two different safety policies
     ck_a=dict(DEFAULTS,coverage_mode='window');load_safety(test_strat_dir,ck_a,safety_file=preset_files[0]['path'])
     ck_b=dict(DEFAULTS,coverage_mode='window');load_safety(test_strat_dir,ck_b,safety_file=preset_files[1]['path'])
     assert strategy_run_key('db',ck_a,cd_prof,'tok','aux')!=strategy_run_key('db',ck_b,cd_prof,'tok','aux')
     # 3) Timed cooldown policy file: 2 losses -> 10m cooldown (skips 2 rounds), auto-resumes, halts at DD>=10U
     pol_cd=Path(tmp5)/'pol_cd.py'
     pol_cd.write_text('NAME="tc"\nSETTINGS={"initial_cash":100.0,"latency_ms":0,"signal_max_age_seconds":5,"fee_bps_override":0,"slippage_bps":200}\nLIMITS={"max_order_usdt":5.0,"max_round_gross_usdt":5.0,"consecutive_loss_limit":2,"loss_streak_reset_minutes":120,"loss_cooldown_minutes":10,"max_peak_drawdown_usdt":10.0}\n',encoding='utf-8')
     cfg_cd=dict(DEFAULTS,database=str(cd_db),output=str(Path(tmp5)/'out_cd'),day='',coverage_mode='window',beijing_hours=[],profiles=[cd_prof],_isolated_report_root=str(Path(tmp5)/'rep_cd'),_disable_round_cache=True,_range_start_ms=1000000,_range_end_ms=4000000)
     load_safety(test_strat_dir,cfg_cd,safety_file=str(pol_cd))
     sums_cd,rep_cd=run_backtest(cfg_cd)
     with (rep_cd/'trades.csv').open(encoding='utf-8-sig',newline='') as f:rows_cd=list(csv.DictReader(f))
     rs_cd=[row['reason'] for row in rows_cd]
     assert rs_cd[0]=='settlement' and rs_cd[1]=='settlement', rs_cd
     assert rs_cd[2]=='safety:loss_cooldown' and rs_cd[3]=='safety:loss_cooldown', rs_cd
     assert rs_cd[4]=='settlement' and rs_cd[5]=='settlement', rs_cd
     assert all(r=='safety:peak_drawdown_limit' for r in rs_cd[6:]), rs_cd
     assert sums_cd[0]['risk_status']=='回撤熔断', sums_cd[0]
     # 4) Rolling window loss policy file: 15m net loss >= 5U -> 10m cooldown
     pol_rw=Path(tmp5)/'pol_rw.py'
     pol_rw.write_text('NAME="rw"\nSETTINGS={"initial_cash":100.0,"latency_ms":0,"signal_max_age_seconds":5,"fee_bps_override":0,"slippage_bps":200}\nLIMITS={"max_order_usdt":5.0,"max_round_gross_usdt":5.0,"rolling_loss_window_minutes":15,"rolling_loss_limit_usdt":5.0,"loss_cooldown_minutes":10,"max_peak_drawdown_usdt":50.0}\n',encoding='utf-8')
     cfg_rw=dict(DEFAULTS,database=str(cd_db),output=str(Path(tmp5)/'out_rw'),day='',coverage_mode='window',beijing_hours=[],profiles=[cd_prof],_isolated_report_root=str(Path(tmp5)/'rep_rw'),_disable_round_cache=True,_range_start_ms=1000000,_range_end_ms=4000000)
     load_safety(test_strat_dir,cfg_rw,safety_file=str(pol_rw))
     sums_rw,rep_rw=run_backtest(cfg_rw)
     with (rep_rw/'trades.csv').open(encoding='utf-8-sig',newline='') as f:rows_rw=list(csv.DictReader(f))
     rs_rw=[row['reason'] for row in rows_rw]
     assert rs_rw[2]=='safety:loss_cooldown' and rs_rw[3]=='safety:loss_cooldown', rs_rw
     assert rs_rw[4]=='settlement' and rs_rw[5]=='settlement', rs_rw
     assert rs_rw[6]=='safety:loss_cooldown', rs_rw
     # 5) Unbounded cash policy file: runs all 10 rounds even when initial_cash (2.0) < stake (3.0)
     pol_ub=Path(tmp5)/'pol_ub.py'
     pol_ub.write_text('NAME="ub"\nSETTINGS={"initial_cash":2.0,"latency_ms":0,"signal_max_age_seconds":5,"fee_bps_override":0,"slippage_bps":200}\nLIMITS={"allow_flip":True,"allow_reentry":True,"unbounded_cash":True}\n',encoding='utf-8')
     cfg_ub=dict(DEFAULTS,database=str(cd_db),output=str(Path(tmp5)/'out_ub'),day='',coverage_mode='window',beijing_hours=[],profiles=[cd_prof],_isolated_report_root=str(Path(tmp5)/'rep_ub'),_disable_round_cache=True,_range_start_ms=1000000,_range_end_ms=4000000)
     load_safety(test_strat_dir,cfg_ub,safety_file=str(pol_ub))
     sums_ub,_=run_backtest(cfg_ub)
     assert sums_ub[0]['closed_rounds']==10 and sums_ub[0]['risk_status']=='正常', sums_ub[0]
    finally:
     globals()['SAFETY_MODULE']=saved_safety_mod
  finally:
   STRATEGY_SIGNALS.pop('cd_test',None)
 print('PASS: fees/depth, no future signal, take-profit, data safeguards, shadow recovery and peak-drawdown stops. Synthetic only.')


def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--headless',action='store_true');p.add_argument('--db');p.add_argument('--output');p.add_argument('--day');p.add_argument('--selftest',action='store_true');p.add_argument('--real-package-selftest-output');a=p.parse_args()
 if a.real_package_selftest_output:
  result={'ok':False}
  try:
   from real_trader import CredentialStore, PredictRealClient, API_CREDENTIAL, KEY_CREDENTIAL
   cfg_path=USER_DIR/'real_trading.json'
   cfg=json.loads(cfg_path.read_text(encoding='utf-8')) if cfg_path.is_file() else {}
   account=str(cfg.get('predict_account','')).strip()
   api=CredentialStore.read(API_CREDENTIAL)
   key=CredentialStore.read_private_key(KEY_CREDENTIAL)
   if not account:raise ValueError('缺少Predict账户地址')
   if not api:raise ValueError('缺少API Key')
   client=PredictRealClient(api,key,account)
   result={'ok':True,'signer_ready':bool(client.signer_address),'key_length':len(key),'api_length':len(api)}
  except Exception as error:
   result={'ok':False,'error_type':type(error).__name__,'error':str(error)[:500]}
  Path(a.real_package_selftest_output).write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')
  return
 if a.selftest:selftest();return
 if not a.headless:gui();return
 c=load_config()
 strat_dir=str(c.get('strategy_folder','')).strip()
 if not strat_dir:raise ValueError('未配置策略文件夹，请先在界面“文件选择”中设置策略文件路径。')
 load_safety(strat_dir,c)
 c['profiles']=load_strategy_folder(strat_dir,c)
 if a.db:c['database']=a.db
 if a.output:c['output']=a.output
 if a.day:c['day']=a.day
 sums,out=run_backtest(c,print)
 for r in sums:print(r['strategy'],'已知净收益=',round(r['known_net_profit'],4) if r['known_net_profit'] is not None else '未回测','有效局=',r['closed_rounds'],'不确定局=',r['uncertain_rounds'])
 print('结果文件夹:',out)



VIEW_FIELDS=['ts','sample_ms','round_id','target_price','reference_price','spot_price','up_bid','up_ask','down_bid','down_ask']


def read_dataset(path):
 """Read any selected collector database or exported CSV; no fixed script/data path."""
 path=Path(path).expanduser().resolve();rows=[];rounds={};kind='sqlite'
 if path.suffix.lower()=='.csv':
  kind='csv'
  with path.open(encoding='utf-8-sig',newline='') as f:
   for source in csv.DictReader(f):
    if not finite(source.get('ts')):continue
    r={k:float(source[k]) if k!='round_id' and finite(source.get(k)) else source.get(k) if k=='round_id' else None for k in VIEW_FIELDS}
    r['ts']=float(source['ts']);r['round_id']=r.get('round_id') or 'csv-'+str(int(r['ts'])//300*300);rows.append(r)
 else:
  db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=20);db.row_factory=sqlite3.Row
  try:
   names={r['name'] for r in db.execute('PRAGMA table_info(samples)')}
   if 'ts' not in names:raise ValueError('该文件不是采集器数据库：缺少samples.ts')
   columns=','.join('"'+k+'"' if k in names else 'NULL AS "'+k+'"' for k in VIEW_FIELDS)
   db.execute('BEGIN')
   rows=[dict(r) for r in db.execute('SELECT '+columns+' FROM samples ORDER BY ts')]
   if db.execute("SELECT 1 FROM sqlite_master WHERE name='rounds'").fetchone():
    rounds={r['id']:dict(r) for r in db.execute('SELECT * FROM rounds')}
  finally:db.close()
 if not rows:raise ValueError('文件中没有有效的时间序列记录')
 rows.sort(key=lambda r:r['ts'])
 for r in rows:
  if not finite(r['ts']):raise ValueError('数据中有无效时间戳')
  r['_t']=float(r['ts'])
 return dict(path=str(path),kind=kind,rows=rows,rounds=rounds,
             first=rows[0]['_t'],last=rows[-1]['_t']+1,
             dates=sorted({local(r['_t'])[:10] for r in rows}))



def trade_event_marks(trade,events,strategy):
 marks=[];first_side=trade.get('side','');last_side=first_side
 for event in events:
  if event.get('event')=='buy_opposite':last_side=event.get('side',last_side)
 candidates=[]
 if trade.get('entry_time'):candidates.append((trade['entry_time'],'buy',first_side,'买涨' if first_side=='up' else '买跌'))
 if trade.get('exit_time'):
  kind='settlement' if trade.get('reason')=='settlement' else 'sell'
  candidates.append((trade['exit_time'],kind,last_side,'到期结算' if kind=='settlement' else '卖涨' if last_side=='up' else '卖跌'))
 for event in events:
  if event.get('event') in ('buy_opposite','sell_original'):
   kind='buy' if event['event']=='buy_opposite' else 'sell';side=event.get('side','')
   candidates.append((event['time'],kind,side,('换边买' if kind=='buy' else '卖原仓')+('涨' if side=='up' else '跌')))
 for stamp,kind,side,title in candidates:
  t=datetime.strptime(stamp,'%Y-%m-%d %H:%M:%S').replace(tzinfo=TZ).timestamp()
  marks.append(dict(time=t,kind=kind,side=side,round_id=trade['round_id'],title=title,label=strategy+' | '+title+' '+stamp+' | 单局净盈亏 '+str(trade.get('pnl','—'))+' USDT'))
 return marks


class DesktopApp:
 def __init__(self,root):
  import tkinter as tk
  from tkinter import ttk
  import quant_ui as ui
  self.tk,self.ttk,self.root=tk,ttk,root
  root.title('BTC 5M QUANT')
  root.geometry('%dx%d'%(min(1536,root.winfo_screenwidth()-32),min(1024,root.winfo_screenheight()-94)))
  root.minsize(1100,680)
  self.settings=load_config();self.dataset=None;self.start=self.end=0;self.cache={};self.events=queue.Queue();self.drag=None;self.drop_refs=None;self.backtest_selection={};self.strategy_selector_window=None;self.strategy_selector_body=None
  self.loading_dataset=False;self.pending_dataset=None;self.exporting=False
  self.backtest_generation=0;self.backtest_cancel_event=None;self.backtest_pause_event=None
  self.strategy_folder=tk.StringVar(value=self.settings.get('strategy_folder',''))
  self.safety_folder=tk.StringVar(value=self.settings.get('safety_folder',''))
  self.safety_policies=[]
  self.safety_policy_label=tk.StringVar(value='')
  self._file_picker_window=None
  self.backtest_range_start=tk.StringVar(value=self.settings.get('backtest_range_start',''))
  self.backtest_range_end=tk.StringVar(value=self.settings.get('backtest_range_end',''))
  self.bt_start_date=tk.StringVar();self.bt_start_hour=tk.StringVar();self.bt_start_minute=tk.StringVar()
  self.bt_end_date=tk.StringVar();self.bt_end_hour=tk.StringVar();self.bt_end_minute=tk.StringVar()
  self.backtest_start_map={};self.backtest_end_map={};self.backtest_start_values=[];self.backtest_end_values=[]
  self.filename=tk.StringVar(value='拖入采集数据库，或点击“文件选择”');self.status=tk.StringVar(value='支持采集器.sqlite/.db与导出的.csv。数据库可回测，CSV用于看曲线。')
  self.period=tk.StringVar(value='单日');self.date=tk.StringVar();self.start_text=tk.StringVar();self.end_text=tk.StringVar()
  self.summary_period=tk.StringVar(value='全部')

  self.strategy=tk.StringVar(value=self.settings['profiles'][0]['name'] if self.settings.get('profiles') else '');self.metrics=tk.StringVar(value='选择数据后即可浏览所有时刻；回测结果会显示在这里。')
  ui.theme(root)
  ui.nav(self)
  outer=self.history_host
  self.desk_status=tk.StringVar(value='等待载入')
  controls=ui.bar(outer,104,vertical=7)
  def caption(row,text):
   ui.label(row,text,14,ui.SOFT).pack(side='left',padx=(10,7))

  # Row 1: always-visible backtest range + right-aligned data source controls (aligned with Row 2).
  range_row=tk.Frame(controls,bg=ui.CARD)
  range_row.pack(fill='x',pady=(1,5))
  caption(range_row,'回测区间')
  ui.label(range_row,'起',14,ui.SOFT).pack(side='left',padx=(0,4))
  self.bt_start_date_box=ttk.Combobox(range_row,textvariable=self.bt_start_date,state='readonly',width=10,style='Compact.TCombobox',font=ui.font(14));self.bt_start_date_box.pack(side='left')
  self.bt_start_hour_box=ttk.Combobox(range_row,textvariable=self.bt_start_hour,state='readonly',width=3,style='Compact.TCombobox',font=ui.font(14));self.bt_start_hour_box.pack(side='left',padx=2)
  self.bt_start_minute_box=ttk.Combobox(range_row,textvariable=self.bt_start_minute,state='readonly',width=3,style='Compact.TCombobox',font=ui.font(14));self.bt_start_minute_box.pack(side='left')
  ui.label(range_row,'至',14,ui.SOFT).pack(side='left',padx=(8,4))
  self.bt_end_date_box=ttk.Combobox(range_row,textvariable=self.bt_end_date,state='readonly',width=10,style='Compact.TCombobox',font=ui.font(14));self.bt_end_date_box.pack(side='left')
  self.bt_end_hour_box=ttk.Combobox(range_row,textvariable=self.bt_end_hour,state='readonly',width=3,style='Compact.TCombobox',font=ui.font(14));self.bt_end_hour_box.pack(side='left',padx=2)
  self.bt_end_minute_box=ttk.Combobox(range_row,textvariable=self.bt_end_minute,state='readonly',width=3,style='Compact.TCombobox',font=ui.font(14));self.bt_end_minute_box.pack(side='left')
  self.bt_start_date_box.bind('<<ComboboxSelected>>',lambda event:self.boundary_changed('start','date'))
  self.bt_start_hour_box.bind('<<ComboboxSelected>>',lambda event:self.boundary_changed('start','hour'))
  self.bt_start_minute_box.bind('<<ComboboxSelected>>',lambda event:self.boundary_changed('start','minute'))
  self.bt_end_date_box.bind('<<ComboboxSelected>>',lambda event:self.boundary_changed('end','date'))
  self.bt_end_hour_box.bind('<<ComboboxSelected>>',lambda event:self.boundary_changed('end','hour'))
  self.bt_end_minute_box.bind('<<ComboboxSelected>>',lambda event:self.boundary_changed('end','minute'))
  ui.button(range_row,'应用范围',self.apply_backtest_range,'Compact.',gap=2)
  ui.button(range_row,'使用当前显示范围',self.use_view_as_backtest_range,'Compact.',gap=2)
  ui.button(range_row,'全部数据',self.clear_backtest_range,'Compact.',gap=2)
  data_range_label=ui.label(range_row,'等待载入数据',14,ui.CYAN,width=1,anchor='e')
  data_range_label.pack(side='right',fill='x',expand=True,padx=(12,8))
  _data_tip=tk.Label(range_row,text='',font=ui.font(12),bg=ui.FIELD,fg=ui.TEXT,padx=8,pady=3)
  def _show_data_tip(active):
   parts=[]
   path_txt=self.filename.get().strip()
   if path_txt:
    parts.append(path_txt)
   full_a=next(iter(self.backtest_start_values),'')
   full_b=next(reversed(self.backtest_end_values),'')
   sel_a=self.backtest_range_start.get()
   sel_b=self.backtest_range_end.get()
   if full_a and full_b:
    parts.append(f'数据范围：{full_a} ~ {full_b}')
   if sel_a and sel_b and (sel_a!=full_a or sel_b!=full_b):
    parts.append(f'下次回测：{sel_a} ~ {sel_b}')
   if active and parts:
    _data_tip.configure(text='  |  '.join(parts))
    _data_tip.place(in_=data_range_label,relx=1.0,rely=0.5,x=-6,anchor='e')
    _data_tip.lift()
   else:
    _data_tip.place_forget()
  data_range_label.bind('<Enter>',lambda e:_show_data_tip(True))
  data_range_label.bind('<Leave>',lambda e:_show_data_tip(False))

  _data_label_width=[600]
  def _short_ts(s):
   return s[5:] if len(s)>=16 and s[4]=='-' and s[7]=='-' else s
  def describe_range(*_):
   full_a=next(iter(self.backtest_start_values),'')
   full_b=next(reversed(self.backtest_end_values),'')
   if full_a and full_b:
    w=_data_label_width[0]
    if w>=390:
     data_range_label.configure(text=f'数据范围：{full_a}  ~  {full_b}',font=ui.font(14),fg=ui.CYAN)
    elif w>=240:
     data_range_label.configure(text=f'{_short_ts(full_a)} ~ {_short_ts(full_b)}',font=ui.font(12),fg=ui.CYAN)
    else:
     data_range_label.configure(text=f'至 {_short_ts(full_b)}',font=ui.font(12),fg=ui.CYAN)
   else:
    data_range_label.configure(text='等待载入数据',font=ui.font(14),fg=ui.MUTED)
  def fit_range(e):
   _data_label_width[0]=e.width
   describe_range()
  data_range_label.bind('<Configure>',fit_range)
  self.describe_range=describe_range
  for v in (self.backtest_range_start,self.backtest_range_end,self.filename):
   v.trace_add('write',describe_range)
  describe_range()

  tk.Frame(controls,bg=ui.LINE,height=1).pack(fill='x')

  # Row 2: strategy selection, run/pause controls, safety policy selector, and folder picker.
  strategies=tk.Frame(controls,bg=ui.CARD)
  strategies.pack(fill='both',expand=True,pady=(5,0))
  caption(strategies,'策略')
  self.strategy_select_button=ui.button(strategies,'选择策略',self.open_strategy_selector,width=16,gap=1)
  self.rebuild_backtest_selector(self.settings['profiles'],initial=True)
  self.run_backtest_button=ui.button(strategies,'开始回测',self.toggle_backtest,'Accent.',width=10,gap=13)
  self.pause_backtest_button=ui.button(strategies,'暂停回测',self.toggle_backtest_pause,width=10,gap=10,state='disabled')
  caption(strategies,'安全策略')
  self.safety_policy_box=ttk.Combobox(strategies,textvariable=self.safety_policy_label,state='readonly',width=28,style='Compact.TCombobox',font=ui.font(14))
  self.safety_policy_box.pack(side='left',padx=(0,8))
  self.safety_policy_box.bind('<<ComboboxSelected>>',self.on_safety_policy_changed)
  self.refresh_safety_policies()
  self.file_picker_button=ui.button(strategies,'文件选择',self.open_file_picker,'Compact.','right',width=12)
  footer_host,footer=ui.card(outer,vertical=8)
  footer_host.configure(height=58)
  footer_host.pack(side='bottom',fill='x',pady=(10,0))
  self.import_backtest_button=ui.button(footer,'↓  导入回测数据',self.import_backtest_data)
  self.export_backtest_button=ui.button(footer,'↑  导出回测数据',self.export_backtest_data)
  self.progress_text=tk.StringVar(value='就绪')
  ui.label(footer,var=self.progress_text,color=ui.SOFT,size=14).pack(side='right',padx=9)
  self.progress_bar=ttk.Progressbar(footer,style='Accent.Horizontal.TProgressbar',length=260,maximum=100)
  self.progress_bar.pack(side='right',padx=9)
  self.status_label=ui.label(footer,var=self.status,color=ui.CYAN,size=14,anchor='w',width=1)
  self.status_label.pack(side='left',fill='x',expand=True,padx=14)
  self.cursor=tk.StringVar(value='滚轮缩放，左键拖动平移，双击进入单局。')
  self.notebook=ttk.Notebook(outer,style='Main.TNotebook');self.notebook.pack(fill='both',expand=True)
  self.chart_tab=ttk.Frame(self.notebook);self.notebook.add(self.chart_tab,text='行情曲线')
  self.build_inapp_tabs()
  ttk.Label(self.chart_tab,textvariable=self.cursor,style='Muted.TLabel',padding=5).pack(side='bottom',fill='x')
  self.canvas=tk.Canvas(self.chart_tab,background=ui.CARD,highlightthickness=1,highlightbackground=ui.LINE);self.canvas.pack(fill='both',expand=True)
  # A normal packed toolbar owns its height; no widgets overlay the canvas.
  self.chart_controls=ttk.Frame(self.chart_tab,padding=(6,3))
  self.chart_controls.pack(side='top',fill='x',before=self.canvas)
  ttk.Label(self.chart_controls,text='显示范围').pack(side='left',padx=(0,5))
  self.period_box=ttk.Combobox(self.chart_controls,textvariable=self.period,values=['全部时间','每周','单日','单局五分钟'],state='readonly',width=10,style='Compact.TCombobox',font=ui.font(14))
  self.period_box.pack(side='left')
  self.period_box.bind('<<ComboboxSelected>>',self.apply_range)
  ttk.Label(self.chart_controls,text='定位日期').pack(side='left',padx=(10,5))
  self.date_box=ttk.Combobox(self.chart_controls,textvariable=self.date,state='readonly',width=11,style='Compact.TCombobox',font=ui.font(14))
  self.date_box.pack(side='left',padx=(0,6));self.date_box.bind('<<ComboboxSelected>>',self.date_changed)
  self.previous_round_button=ui.button(self.chart_controls,'◀ 上一天',lambda:self.shift(-1),'Compact.',gap=3,state='disabled')
  self.next_round_button=ui.button(self.chart_controls,'下一天 ▶',lambda:self.shift(1),'Compact.',gap=3,state='disabled')
  tk.Frame(self.chart_controls,bg=ui.LINE,width=1,height=22).pack(side='left',padx=(9,10))
  ttk.Label(self.chart_controls,text='查看策略').pack(side='left')
  self.chart_strategy_box=ttk.Combobox(self.chart_controls,textvariable=self.strategy,values=[p['name'] for p in self.settings['profiles']],state='readonly',width=26,style='Compact.TCombobox')
  self.chart_strategy_box.pack(side='left',padx=(6,12))
  self.chart_strategy_box.bind('<<ComboboxSelected>>',lambda event:self.show_result())
  for text,color in [('▲ 买涨  ■ 卖涨','#2563eb'),('▼ 买跌  ■ 卖跌','#c598ff'),('◆ 结算','#64748b')]:
   tk.Label(self.chart_controls,text=text,bg='#091828',fg=color,font=('Microsoft YaHei UI',9)).pack(side='left',padx=(0,10))
  self.canvas.bind('<Map>',lambda event:self.draw())
  self.canvas.bind('<Configure>',lambda e:self.draw());self.canvas.bind('<Motion>',self.hover);self.canvas.bind('<MouseWheel>',self.wheel)
  self.canvas.bind('<Button-4>',lambda e:self.linux_wheel(e,1));self.canvas.bind('<Button-5>',lambda e:self.linux_wheel(e,-1))
  self.canvas.bind('<ButtonPress-1>',self.drag_start);self.canvas.bind('<B1-Motion>',self.drag_move);self.canvas.bind('<ButtonRelease-1>',self.drag_end)
  self.canvas.bind('<Double-1>',self.open_clicked_round)
  from live_simulator import LiveSimulationPanel
  self.live_panel=LiveSimulationPanel(self.live_host,tk,ttk,dict(
   profiles=lambda:self.settings['profiles'],reload=lambda:self.reload_strategies(quiet=False),runtime=self.live_runtime,
   get_selection=lambda:self.settings.get('live_selected',[]),save_selection=self.save_live_selection,
   history_db=lambda:self.dataset['path'] if self.dataset and self.dataset.get('kind')=='sqlite' else self.settings.get('database',''),
   config_paths=lambda:[ROOT/'config.py',Path.cwd()/'config.py',ROOT/'btc_recorder_v2'/'config.py',ROOT.parent/'config.py',ROOT.parent/'btc_recorder_v2'/'config.py'],
   risk_path=lambda:USER_DIR/'live_daily_risk.json',report_path=lambda:USER_DIR/'live_last_report.json'))
  from real_trader import RealTradingPanel
  self.real_panel=RealTradingPanel(self.real_host,tk,ttk,dict(
   profiles=lambda:self.settings['profiles'],runtime=self.live_runtime,
   history_db=lambda:self.dataset['path'] if self.dataset and self.dataset.get('kind')=='sqlite' else self.settings.get('database',''),
   config_path=lambda:USER_DIR/'real_trading.json',ledger_path=lambda:default_data_root()/'真实盘账本'/'real_trading.sqlite',
   log_dir=lambda:default_data_root()/'真实交易日志'))
  self.real_panel.lock_status=self.lock_status
  self.show_mode('history')
  self.install_drop();root.after(100,self.poll);root.after(150,lambda:self.reload_strategies(quiet=True))
  root.after(250,self.load_remembered_database)
  root.protocol('WM_DELETE_WINDOW',self.close)

 def show_mode(self,mode):
  self.current_mode=mode
  import quant_ui as ui
  for kind,(button,line) in self.nav_items.items():
   host=getattr(self,kind+'_host')
   button.configure(fg=ui.CYAN if mode==kind else ui.SOFT)
   line.configure(bg=ui.CYAN if mode==kind else ui.NAV)
   if kind!=mode:host.pack_forget()
  getattr(self,mode+'_host').pack(fill='both',expand=True)
  self.root.title('BTC 5M QUANT   ·   '+self.nav_items[mode][0].cget('text'))
  if mode!='history':getattr(self,mode+'_panel').refresh_profiles()

 def live_runtime(self,name):
  profile=next(p for p in self.settings['profiles'] if p['name']==name)
  live_settings=copy.deepcopy(self.settings)
  live_settings.update({k:BUILTIN_SAFETY.PAPER_SETTINGS[k] for k in ('initial_cash','latency_ms','signal_max_age_seconds','fee_bps_override','slippage_bps')})
  return dict(profile=copy.deepcopy(profile),decide=STRATEGY_SIGNALS[name],exit=STRATEGY_EXITS.get(name),sizer=STRATEGY_SIZERS.get(name),
              safety=BUILTIN_SAFETY,settings=live_settings)

 def help(self):
  from quant_ui import dialogs as messagebox
  messagebox.showinfo('使用说明','1. 点击“文件选择”按钮统一设置并刷新数据文件、策略文件夹与安全策略文件夹（程序不内设默认路径，会自动记忆上次选择的位置）。也可直接将采集数据库拖入窗口。\n2. 数据文件可以放在任何位置，也可直接拖入窗口。若窗口以管理员权限运行，普通资源管理器可能不能向其拖放。\n3. 行情显示支持全部时间、单日和单局五分钟。全部时间与单日模式可用滚轮围绕鼠标缩放、按住左键拖动平移；双击行情进入对应一局。\n4. 图一：参考价绿、现货灰、目标线黄虚线；图二：涨绿跌红，买入实线、卖出虚线。曲线顶部切换查看策略，买卖和结算标记显示在BTC价格图上。\n5. 点击策略选择框可连续勾选多项。在“文件选择”弹窗内点击各路径右侧的圆形箭头即可单独刷新对应文件或目录。刷新或更换数据和策略、重新勾选、修改区间均不打断回测，改动在下次回测生效。点击“开始回测”会清除上次汇总，需留存请先导出。回测期间该按钮变为“取消回测”。点击“暂停回测”后可原地点击“恢复回测”，取消后清空本轮结果。\n6. 需要排查数据时，导出回测数据，在压缩包的“回测结果”中查看 round_coverage.csv（整局采样与排除原因）和 trades.csv（交易相关缺口）。\n7. CSV缺少完整盘口，只能看曲线。\n\n'+HELP)

 def backtest_active(self):
  return self.backtest_cancel_event is not None

 def toggle_backtest(self):
  if self.backtest_active():self.cancel_backtest()
  else:self.backtest()

 def update_run_controls(self):
  active=self.backtest_active()
  running=active and not self.backtest_cancel_event.is_set()
  can_start=not active and not self.loading_dataset and not self.exporting
  self.run_backtest_button.configure(text='取消回测' if active else '开始回测',
      style='Danger.TButton' if active else 'Accent.TButton',state='normal' if running or can_start else 'disabled')
  self.pause_backtest_button.configure(state='normal' if running else 'disabled',
      text='恢复回测' if running and self.backtest_pause_event.is_set() else '暂停回测')
  self.import_backtest_button.configure(state='disabled' if active else 'normal')
  self.export_backtest_button.configure(state='disabled' if active or self.exporting else 'normal')
  if hasattr(self,'safety_policy_box'):
   self.safety_policy_box.configure(state='disabled' if active else 'readonly')
  if hasattr(self,'file_picker_button'):
   self.file_picker_button.configure(state='disabled' if active else 'normal')

 def cancel_backtest(self):
  if not self.backtest_active() or self.backtest_cancel_event.is_set():return
  self.backtest_cancel_event.set();self.backtest_pause_event.clear()
  self.update_run_controls()
  self.desk_status.set('正在取消');self.status.set('正在取消回测，等待计算进程退出…')

 def toggle_backtest_pause(self):
  if not self.backtest_active() or self.backtest_cancel_event.is_set():return
  if self.backtest_pause_event.is_set():
   self.desk_status.set('回测中');self.backtest_pause_event.clear();self.status.set('已恢复回测…')
  else:
   self.desk_status.set('回测已暂停');self.backtest_pause_event.set();self.status.set('回测已暂停，实时盘继续独立运行。')
  self.update_run_controls()

 def reload(self):
  if self.dataset:self.load(self.dataset['path'])

 def load_remembered_database(self):
  path=str(self.settings.get('database','')).strip()
  if path and Path(path).is_file() and not self.loading_dataset:self.load(path)

 def set_progress(self,state,message=None,value=None):
  if message is not None:self.status.set(message)
  if hasattr(self,'desk_status'):
   self.desk_status.set({'indeterminate':'处理中','determinate':'回测中','done':'回测完成' if message and '回测' in message else '已就绪','error':'操作失败'}.get(state,'已就绪'))
  if not hasattr(self,'progress_bar'):return
  if state=='indeterminate':
   self.progress_bar.configure(mode='indeterminate');self.progress_bar.start(12)
   self.progress_text.set('处理中…');self.status_label.configure(fg='#0ae8f3')
  elif state=='determinate':
   self.progress_bar.stop();self.progress_bar.configure(mode='determinate')
   pct=max(0.0,min(100.0,float(value or 0.0)))
   self.progress_bar['value']=pct;self.progress_text.set('%.0f%%'%pct);self.status_label.configure(fg='#0ae8f3')
  elif state=='done':
   self.progress_bar.stop();self.progress_bar.configure(mode='determinate');self.progress_bar['value']=100
   self.progress_text.set('100%');self.status_label.configure(fg='#41efbf')
  elif state=='error':
   self.progress_bar.stop();self.progress_bar.configure(mode='determinate');self.progress_bar['value']=0
   self.progress_text.set('✗ 失败');self.status_label.configure(fg='#ff7188')
  else:
   self.progress_bar.stop();self.progress_bar.configure(mode='determinate');self.progress_bar['value']=0
   self.progress_text.set('就绪');self.status_label.configure(fg='#c1d2e7')

 def load(self,path):
  # File previews have their own lifetime. Coalesce rapid drops to the last path.
  if self.loading_dataset:
   self.pending_dataset=path;return
  self.loading_dataset=True;self.update_run_controls()
  foreground=not self.backtest_active()
  if foreground:self.set_progress('indeterminate','正在读取/刷新数据文件和时间范围…')
  def worker():
   try:
    data=read_dataset(path)
    data['_plot_times']=[r['_t'] for r in data['rows']]
    self.events.put(('loaded',(foreground,data)))
   except Exception as e:self.events.put(('load_error',(foreground,str(e))))
  threading.Thread(target=worker,daemon=True).start()

 def dataset_event(self,action,payload):
  foreground,data=payload
  self.loading_dataset=False
  if self.pending_dataset is not None:
   path,self.pending_dataset=self.pending_dataset,None
   self.load(path);return
  self.update_run_controls()
  if action=='load_error':
   from quant_ui import dialogs as messagebox
   if foreground:self.set_progress('error','失败：'+data)
   messagebox.post('error','读取数据失败',data);return
  self._line_key=None;self._line_data=None
  if getattr(self,'_line_task',None):self._line_task[1].set()
  self.dataset=data;self.plot_times=data.pop('_plot_times')
  self.clear_view_indexes()
  self.filename.set(data['path'])
  self.date_box['values']=data['dates']
  self.settings['last_data_dir']=str(Path(data['path']).parent)
  if data['kind']=='sqlite':self.settings['database']=data['path']
  self.save_settings()
  if foreground:
   self.set_progress('done','✓ 文件加载成功｜%s 至 %s（北京时间）｜%s条采样｜%s个日期｜%s'%(local(data['first']),local(data['last']),len(data['rows']),len(data['dates']),'CSV仅看图' if data['kind']=='csv' else '数据库可回测'))
   if self.cache:self.desk_status.set('显示上次回测')
  self.refresh_backtest_range_choices()
  self.show_day(data['dates'][-1])
  self.show_result()

 def parse_time(self,text):return datetime.strptime(text.strip(),'%Y-%m-%d %H:%M:%S').replace(tzinfo=TZ).timestamp()
 def sync_times(self):
  self.start_text.set(local(self.start));self.end_text.set(local(self.end))
  if hasattr(self,'previous_round_button'):
   mode=self.period.get()
   if self.dataset is not None and mode=='单局五分钟':
    first=int(self.dataset['first'])//300*300;last=int(self.dataset['last']-1)//300*300
    self.previous_round_button.configure(text='◀ 上一局',state='normal' if self.start>first else 'disabled')
    self.next_round_button.configure(text='下一局 ▶',state='normal' if self.start<last else 'disabled')
   elif self.dataset is not None and mode=='每周':
    weeks=self.week_dates()
    current=week_start(self.date.get())
    self.previous_round_button.configure(text='◀ 上一周',state='normal' if current>min(weeks) else 'disabled')
    self.next_round_button.configure(text='下一周 ▶',state='normal' if current<max(weeks) else 'disabled')
   elif self.dataset is not None and mode=='单日':
    dates=self.dataset.get('dates',[]);cur=self.date.get()
    if cur in dates:
     idx=dates.index(cur);has_prev=idx>0;has_next=idx<len(dates)-1
    else:
     has_prev=any(d<cur for d in dates);has_next=any(d>cur for d in dates)
    self.previous_round_button.configure(text='◀ 上一天',state='normal' if has_prev else 'disabled')
    self.next_round_button.configure(text='下一天 ▶',state='normal' if has_next else 'disabled')
   else:
    self.previous_round_button.configure(text='◀ 上一局',state='disabled')
    self.next_round_button.configure(text='下一局 ▶',state='disabled')
 def show_all_time(self):
  if not self.dataset:return
  self.period.set('全部时间');self.start=self.dataset['first'];self.end=self.dataset['last'];self.sync_times();self.draw()
 def show_single_round(self,anchor):
  if not self.dataset:return
  first=int(self.dataset['first'])//300*300;last=int(self.dataset['last']-1)//300*300
  self.start=max(first,min(last,int(anchor)//300*300));self.end=self.start+300
  self.date.set(local(self.start)[:10])
  self.period.set('单局五分钟');self.sync_times();self.draw()
 def show_day(self,date_text=None):
  if not self.dataset:return
  date_text=(date_text or self.date.get()).strip()
  try:day_start=datetime.strptime(date_text,'%Y-%m-%d').replace(tzinfo=TZ).timestamp()
  except ValueError:return
  start=max(self.dataset['first'],day_start);end=min(self.dataset['last'],day_start+86400)
  if end<=start:return
  self.date.set(date_text);self.period.set('单日');self.start,self.end=start,end;self.sync_times();self.draw()
 def week_dates(self):
  # Use the first recorded date in each week; skip gaps between recording sessions.
  dates=self.dataset['dates']
  if getattr(self,'_week_source',None) is not dates:
   self._week_source=dates
   self._weeks={}
   for day in dates:self._weeks.setdefault(week_start(day),day)
  return self._weeks

 def show_week(self,date_text=None):
  if not self.dataset:return
  selected=date_text or self.date.get() or local(self.start)[:10]
  if week_start(selected) not in self.week_dates():selected=self.dataset['dates'][-1]
  self.date.set(selected)
  self.period.set('每周')
  self.start,self.end=self.view_bounds()
  self.sync_times()
  self.draw()

 def apply_range(self,event=None):
  if not self.dataset:return
  if self.period.get()=='全部时间':self.show_all_time()
  elif self.period.get()=='每周':self.show_week()
  elif self.period.get()=='单日':self.show_day()
  else:self.show_single_round(self.start)
 def date_changed(self,event=None):
  if not self.dataset:return
  if self.period.get()=='每周':self.show_week(self.date.get())
  else:self.show_day(self.date.get())
 def shift(self,direction):
  if not self.dataset:return
  mode=self.period.get()
  if mode=='单局五分钟':
   self.show_single_round(self.start+300*direction)
  elif mode=='每周':
   weeks=self.week_dates()
   keys=list(weeks)
   index=keys.index(week_start(self.date.get()))+direction
   if 0<=index<len(keys):self.show_week(weeks[keys[index]])
  elif mode=='单日':
   dates=self.dataset.get('dates',[]);cur=self.date.get()
   if cur in dates:
    target=dates.index(cur)+direction
    if 0<=target<len(dates):self.show_day(dates[target])
   else:
    candidates=[d for d in dates if (d<cur if direction<0 else d>cur)]
    if candidates:self.show_day(candidates[-1] if direction<0 else candidates[0])
 def view_bounds(self):
  if not self.dataset:return 0,1
  if self.period.get()=='每周':
   monday=self.parse_time(week_start(self.date.get())+' 00:00:00')
   return max(self.dataset['first'],monday),min(self.dataset['last'],monday+7*86400)
  if self.period.get()=='单日':
   try:day_start=datetime.strptime(self.date.get(),'%Y-%m-%d').replace(tzinfo=TZ).timestamp()
   except ValueError:return self.dataset['first'],self.dataset['last']
   return max(self.dataset['first'],day_start),min(self.dataset['last'],day_start+86400)
  return self.dataset['first'],self.dataset['last']
 def clamp_view(self,start,end):
  first,last=self.view_bounds();total=max(1,last-first);span=min(total,max(1,end-start))
  start=max(first,min(last-span,start));return start,start+span
 def zoom(self,factor,x):
  if not self.dataset or self.period.get() not in ('全部时间','每周','单日'):return
  first,last=self.view_bounds();left=78;usable=max(1,self.canvas.winfo_width()-100);part=max(0,min(1,(x-left)/usable));span=max(1,self.end-self.start);total=max(1,last-first)
  new=max(min(5,total),min(total,span*factor));anchor=self.start+part*span;self.start,self.end=self.clamp_view(anchor-part*new,anchor+(1-part)*new)
  self.sync_times();self.draw()
 def wheel(self,e):
  if self.period.get()=='单局五分钟':self.shift(-1 if e.delta>0 else 1)
  else:self.zoom(.75 if e.delta>0 else 1.3,e.x)
 def linux_wheel(self,e,direction):
  if self.period.get()=='单局五分钟':self.shift(-1 if direction>0 else 1)
  else:self.zoom(.75 if direction>0 else 1.3,e.x)
 def drag_start(self,e):
  if self.dataset and self.period.get() in ('全部时间','每周','单日'):self.drag=(e.x,self.start,self.end)
 def drag_move(self,e):
  if self.drag and self.dataset and self.period.get() in ('全部时间','每周','单日'):
   x,a,b=self.drag;delta=(e.x-x)/max(1,self.canvas.winfo_width()-100)*(b-a);self.start,self.end=self.clamp_view(a-delta,b-delta);self.sync_times();self.draw()
 def drag_end(self,e):
  if self.drag:
   self.drag=None;self.draw()
 def open_clicked_round(self,e):
  if not self.dataset:return
  t=self.start+(e.x-78)/max(1,self.canvas.winfo_width()-100)*(self.end-self.start)
  self.show_single_round(t)

 def refresh_backtest_range_choices(self):
  starts=[];ends=[]
  if self.dataset and self.dataset.get('kind')=='sqlite':
   recorded={row.get('round_id') for row in self.dataset['rows'] if row.get('round_id')}
   valid=[r for rid,r in self.dataset.get('rounds',{}).items() if rid in recorded and finite(r.get('start')) and finite(r.get('end')) and abs(float(r['end'])-float(r['start'])-300)<=2]
   starts=sorted({datetime.fromtimestamp(float(r['start']),TZ).strftime('%Y-%m-%d %H:%M') for r in valid})
   ends=sorted({datetime.fromtimestamp(float(r['end']),TZ).strftime('%Y-%m-%d %H:%M') for r in valid})
  def make_map(values):
   result={}
   for text in values:
    day,clock=text.split();hour,minute=clock.split(':')
    result.setdefault(day,{}).setdefault(hour,[]).append(minute)
   return result
  self.backtest_start_values=starts;self.backtest_end_values=ends
  self.backtest_start_map=make_map(starts);self.backtest_end_map=make_map(ends)
  self.set_boundary_selection('start',self.backtest_range_start.get() if self.backtest_range_start.get() in starts else (starts[0] if starts else ''))
  self.set_boundary_selection('end',self.backtest_range_end.get() if self.backtest_range_end.get() in ends else (ends[-1] if ends else ''))
  if hasattr(self,'describe_range'):self.describe_range()

 def set_boundary_selection(self,kind,text):
  mapping=self.backtest_start_map if kind=='start' else self.backtest_end_map
  date_var=getattr(self,'bt_'+kind+'_date');hour_var=getattr(self,'bt_'+kind+'_hour');minute_var=getattr(self,'bt_'+kind+'_minute')
  date_box=getattr(self,'bt_'+kind+'_date_box');hour_box=getattr(self,'bt_'+kind+'_hour_box');minute_box=getattr(self,'bt_'+kind+'_minute_box')
  date_box['values']=sorted(mapping)
  if not text or ' ' not in text:
   date_var.set('');hour_var.set('');minute_var.set('');hour_box['values']=();minute_box['values']=();
   (self.backtest_range_start if kind=='start' else self.backtest_range_end).set('');return
  day,clock=text.split();hour,minute=clock.split(':')
  if day not in mapping:day=sorted(mapping)[0 if kind=='start' else -1]
  hours=sorted(mapping[day]);hour=hour if hour in hours else hours[0 if kind=='start' else -1]
  minutes=sorted(set(mapping[day][hour]));minute=minute if minute in minutes else minutes[0 if kind=='start' else -1]
  date_var.set(day);date_box['values']=sorted(mapping);hour_var.set(hour);hour_box['values']=hours;minute_var.set(minute);minute_box['values']=minutes
  (self.backtest_range_start if kind=='start' else self.backtest_range_end).set('%s %s:%s'%(day,hour,minute))

 def boundary_changed(self,kind,level):
  mapping=self.backtest_start_map if kind=='start' else self.backtest_end_map
  date_var=getattr(self,'bt_'+kind+'_date');hour_var=getattr(self,'bt_'+kind+'_hour');minute_var=getattr(self,'bt_'+kind+'_minute')
  hour_box=getattr(self,'bt_'+kind+'_hour_box');minute_box=getattr(self,'bt_'+kind+'_minute_box')
  day=date_var.get()
  if day not in mapping:return
  hours=sorted(mapping[day]);hour=hour_var.get()
  if level=='date' or hour not in hours:hour=hours[0 if kind=='start' else -1];hour_var.set(hour)
  hour_box['values']=hours
  minutes=sorted(set(mapping[day][hour]));minute=minute_var.get()
  if level in ('date','hour') or minute not in minutes:minute=minutes[0 if kind=='start' else -1];minute_var.set(minute)
  minute_box['values']=minutes
  (self.backtest_range_start if kind=='start' else self.backtest_range_end).set('%s %s:%s'%(day,hour,minute))
  self.backtest_range_choice_changed()

 def backtest_range_choice_changed(self):
  try:self.parse_backtest_range()
  except ValueError:
   if not self.backtest_active():self.status.set('请选择一个晚于起点的结束边界。')
   return
  self.apply_backtest_range()

 def parse_backtest_range(self):
  start_text=self.backtest_range_start.get().strip();end_text=self.backtest_range_end.get().strip()
  if not start_text and not end_text:return None,None
  if not start_text or not end_text:raise ValueError('起始和结束时间必须同时填写。')
  try:
   start=datetime.strptime(start_text,'%Y-%m-%d %H:%M').replace(tzinfo=TZ)
   end=datetime.strptime(end_text,'%Y-%m-%d %H:%M').replace(tzinfo=TZ)
  except ValueError as error:raise ValueError('时间格式必须是 YYYY-MM-DD HH:MM。') from error
  if start.minute%5 or end.minute%5 or start.second or end.second:raise ValueError('起始和结束必须落在整五分钟边界，例如 10:00、10:05、10:10。')
  if end<=start:raise ValueError('结束边界必须晚于起始边界。')
  return start.timestamp(),end.timestamp()

 def apply_backtest_range(self):
  from quant_ui import dialogs as messagebox
  try:start,end=self.parse_backtest_range()
  except ValueError as error:messagebox.showerror('回测时间段无效',str(error));return False
  if start is not None:
   self.backtest_range_start.set(datetime.fromtimestamp(start,TZ).strftime('%Y-%m-%d %H:%M'))
   self.backtest_range_end.set(datetime.fromtimestamp(end,TZ).strftime('%Y-%m-%d %H:%M'))
  self.settings['backtest_range_start']=self.backtest_range_start.get().strip();self.settings['backtest_range_end']=self.backtest_range_end.get().strip();self.save_settings()
  if self.backtest_active():return True
  self.show_result()
  if self.cache:self.desk_status.set('显示上次回测')
  label='全部五分钟局' if start is None else '%s 至 %s（结束不包含）'%(self.backtest_range_start.get(),self.backtest_range_end.get())
  self.status.set('下次回测范围为 '+label)
  return True

 def use_view_as_backtest_range(self):
  from quant_ui import dialogs as messagebox
  if not self.dataset:return
  starts=self.backtest_start_values;ends=self.backtest_end_values
  start_choices=[text for text in starts if datetime.strptime(text,'%Y-%m-%d %H:%M').replace(tzinfo=TZ).timestamp()>=self.start]
  end_choices=[text for text in ends if datetime.strptime(text,'%Y-%m-%d %H:%M').replace(tzinfo=TZ).timestamp()<=self.end]
  if not start_choices or not end_choices:
   messagebox.showinfo('显示范围不足','当前显示范围内没有一个完整的五分钟区间。');return
  self.set_boundary_selection('start',start_choices[0]);self.set_boundary_selection('end',end_choices[-1])
  try:start,end=self.parse_backtest_range()
  except ValueError:
   messagebox.showinfo('显示范围不足','当前显示范围内没有一个完整的五分钟区间。');return
  self.apply_backtest_range()

 def clear_backtest_range(self):
  starts=self.backtest_start_values;ends=self.backtest_end_values
  self.set_boundary_selection('start',starts[0] if starts else '');self.set_boundary_selection('end',ends[-1] if ends else '');self.apply_backtest_range()

 def matches_chart(self,result):
  if not result or not self.dataset:return False
  original=result.get('report',{}).get('database')
  return bool(original and os.path.normcase(os.path.abspath(original))==os.path.normcase(os.path.abspath(self.dataset['path'])))

 def clear_view_indexes(self):
  self._coverage_by_date={}
  self._marks_cache={}

 def coverage_by_date(self,result):
  if '_daily_counts' in result:return result['_daily_counts']
  # Imported archives have no in-memory daily index. Aggregate once per folder.
  path=Path(result['output'])
  if not hasattr(self,'_coverage_by_date'):self._coverage_by_date={}
  if path not in self._coverage_by_date:
   try:
    with (path/'round_coverage.csv').open(encoding='utf-8-sig',newline='') as f:
     groups=daily_coverage_counts(csv.DictReader(f))
   except OSError:groups={}
   self._coverage_by_date[path]=groups
  return self._coverage_by_date[path]

 def trades_by_date(self,result):
  if '_by_day' not in result:
   days={}
   for item in result['trades']:
    days.setdefault(item.get('start','')[:10],[]).append(item)
   result['_by_day']=days
  return result['_by_day']

 def update_summary_periods(self):
  if not hasattr(self,'summary_period_box'):return
  dates=set()
  for result in self.cache.values():
   dates.update(self.coverage_by_date(result))
  values=['全部']+sorted(dates)
  if values!=getattr(self,'_display_periods',None):
   self.summary_period_box['values']=values
   self._display_periods=values
  if self.summary_period.get() not in values:self.summary_period.set('全部')

 def summary_period_changed(self,event=None):
  self.show_result()

 def export_backtest_data(self):
  from tkinter import filedialog
  from quant_ui import dialogs as messagebox
  valid=[(name,result) for name,result in self.cache.items() if not result.get('imported')]
  if not valid:
   messagebox.showinfo('没有可导出的结果','请先完成一次回测。');return
  desktop=Path.home()/'Desktop'
  if not desktop.is_dir():desktop=Path.home()
  filename='策略回测数据_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'.zip'
  destination=filedialog.asksaveasfilename(title='导出回测数据',initialdir=str(desktop),initialfile=filename,
   defaultextension='.zip',filetypes=[('ZIP压缩包','*.zip')])
  if not destination:return
  period=self.summary_period.get() or '全部';summary_rows=[]
  for name,result in valid:
   row=dict(self.summary_for_result(result));row.update(strategy=name,period=period);summary_rows.append(row)
  output_dirs=[]
  for _,result in valid:
   folder=Path(result['output'])
   if folder not in output_dirs:output_dirs.append(folder)
  report=valid[0][1]['report']
  strategy_files=report['sources']
  manifest=dict(exported_at=datetime.now(TZ).strftime('%Y-%m-%d %H:%M:%S %z'),
   data_source=report['database'],database_included=False,
   displayed_summary_period=period,backtest_range_start=report['start'],
   backtest_range_end=report['end'],strategies=[name for name,_ in valid],
   safety_policy=report.get('safety_policy',''),
   safety_policy_file=report.get('safety_policy_file',''),
   result_folders=[str(path) for path in output_dirs])
  self.exporting=True;self.update_run_controls()
  self.status.set('正在导出回测数据到：'+str(destination))
  def worker():
   try:
    write_backtest_export(destination,output_dirs,strategy_files,summary_rows,manifest)
    self.events.put(('export_done',str(destination)))
   except Exception as error:self.events.put(('export_error',str(error)))
  threading.Thread(target=worker,daemon=True).start()

 def import_backtest_data(self):
  if self.backtest_active():return
  from tkinter import filedialog
  from quant_ui import dialogs as messagebox
  path=filedialog.askopenfilename(title='导入已完成回测数据',filetypes=[('回测数据压缩包','*.zip'),('所有文件','*.*')])
  if not path:return
  try:
   # A new archive represents a separate result set.  Remove only the
   # previous imported set; live/currently computed results remain intact.
   for old_name in [name for name,result in self.cache.items() if result.get('imported')]:
    self.cache.pop(old_name,None)
   self.settings['profiles']=[p for p in self.settings['profiles'] if not p.get('_imported')]
   root=Path(tempfile.gettempdir())/'BTCReplay'/'imported_backtests'/Path(path).stem
   if root.exists():shutil.rmtree(root,ignore_errors=True)
   root.mkdir(parents=True,exist_ok=True)
   with zipfile.ZipFile(path) as archive:archive.extractall(root)
   summary_path=root/'当前显示汇总.csv'
   if not summary_path.is_file():raise ValueError('压缩包缺少当前显示汇总.csv')
   with summary_path.open(encoding='utf-8-sig',newline='') as f:summary=list(csv.DictReader(f))
   trade_map={};folder_map={}
   for trade_path in (root/'回测结果').glob('*/trades.csv'):
    with trade_path.open(encoding='utf-8-sig',newline='') as f:
     for trade in display_trades(f):
      trade_map.setdefault(trade.get('strategy'),[]).append(trade);folder_map[trade.get('strategy')]=trade_path.parent
   imported=[]
   manifest_path=root/'导出说明.json'
   metadata=json.loads(manifest_path.read_text(encoding='utf-8-sig')) if manifest_path.is_file() else {}
   for row in summary:
    name=row.get('strategy')
    if not name:continue
    for key in ('fees_usdt','known_net_profit','max_realized_drawdown','liquidation_loss'):
     try: row[key]=float(row[key]) if row.get(key) not in ('',None) else None
     except (TypeError,ValueError): row[key]=None
    for key in ('eligible_complete_rounds','excluded_incomplete_rounds','closed_rounds','winning_rounds','losing_rounds','uncertain_rounds'):
     try: row[key]=int(float(row.get(key) or 0))
     except (TypeError,ValueError): row[key]=0
    row.setdefault('strict_complete_rounds',row.get('eligible_complete_rounds',0))
    row.setdefault('window_complete_rounds',row.get('eligible_complete_rounds',0))
    row.setdefault('risk_status','正常')
    self.cache[name]=dict(summary=row,trades=trade_map.get(name,[]),output=folder_map.get(name,root/'回测结果'),report={'database':metadata.get('data_source','')},imported=True)
    imported.append(name)
    if not any(p.get('name')==name for p in self.settings['profiles']):
     self.settings['profiles'].append({'name':name,'path':'','_imported':True})
   if not imported:raise ValueError('压缩包中没有可识别的策略结果')
   self.strategy.set(imported[0]);self.summary_period.set('全部');self.refresh_inapp();self.show_result();self.notebook.select(self.summary_tab)
   self.status.set('✓ 已导入历史回测结果：%s'%Path(path).name)
  except Exception as error:messagebox.showerror('导入回测数据失败',str(error))

 def summary_for_result(self,result,day=None):
  if day is None:day=self.summary_period.get() if hasattr(self,'summary_period') else '全部'
  if not day or day=='全部':return result['summary']
  total,complete,strict,window=self.coverage_by_date(result).get(day,(0,0,0,0))
  trades=self.trades_by_date(result).get(day,[])
  valid=[t for t in trades if t.get('status') in ('closed','closed_with_gap')]
  uncertain=[t for t in trades if t.get('status') in ('unresolved','closed_with_gap')]
  pnls=[]
  for trade in valid:
   try:pnls.append(float(trade['pnl']))
   except (TypeError,ValueError):pass
  equity=peak=drawdown=0.0
  for value in pnls:
   equity+=value;peak=max(peak,equity);drawdown=max(drawdown,peak-equity)
  risk_status='正常'
  liquidation_time='';liquidation_loss=None
  if (any(t.get('reason')=='safety:peak_drawdown_limit' for t in trades)
      or (result['summary'].get('risk_status')=='回撤熔断' and result['summary'].get('liquidation_day')==day)):
   risk_status='回撤熔断'
   if result['summary'].get('liquidation_day')==day:
    liquidation_time=result['summary'].get('liquidation_time','')
    liquidation_loss=result['summary'].get('liquidation_loss')
  return dict(result['summary'],fees_usdt=sum(float(t.get('fees_usdt') or 0.) for t in trades) if all(t.get('fees_usdt') not in (None,'') for t in trades) else None,risk_status=risk_status,liquidation_day=day,
   liquidation_time=liquidation_time,liquidation_loss=liquidation_loss,
   strict_complete_rounds=strict,window_complete_rounds=window,
   eligible_complete_rounds=complete,excluded_incomplete_rounds=total-complete,
   known_net_profit=sum(pnls) if complete else None,closed_rounds=len(valid),
   winning_rounds=sum(v>0 for v in pnls),losing_rounds=sum(v<0 for v in pnls),
   uncertain_rounds=len(uncertain),max_realized_drawdown=drawdown,
   no_entry_rounds=sum(t.get('status')=='no_entry' for t in trades))

 def show_result(self):
  if hasattr(self,'strategy_select_button'):self.update_backtest_selection_label()
  self.update_summary_periods()
  result=self.cache.get(self.strategy.get())
  if result:
   s=self.summary_for_result(result);money='未回测' if s['known_net_profit'] is None else '%.4f USDT'%s['known_net_profit']
   if s.get('risk_status')=='回撤熔断':
    risk='回撤熔断：%s，峰值回撤 %.4f USDT'%(s.get('liquidation_time',''),s.get('liquidation_loss') or 0)
   else:
    risk=s.get('risk_status','正常')
   period='全部日期' if self.summary_period.get()=='全部' else self.summary_period.get()
   self.metrics.set('%s｜净收益 %s｜有效平仓 %s局｜盈利 %s / 亏损 %s｜风控 %s'%(period,money,s['closed_rounds'],s['winning_rounds'],s['losing_rounds'],risk))
  else:self.metrics.set(self.strategy.get()+'｜当前策略暂无回测结果。图中可先查看价格与盘口报价。')
  self.draw()
  self.refresh_inapp()

 def open_file_picker(self):
  from tkinter import filedialog
  import quant_ui as ui
  existing=getattr(self,'_file_picker_window',None)
  if existing is not None and existing.winfo_exists():
   existing.lift();existing.focus_force();return existing
  win=self.tk.Toplevel(self.root)
  self._file_picker_window=win
  win.title('文件选择')
  win.transient(self.root)
  win.resizable(False,False)
  ui.banner(win,'文件选择')
  body=self.tk.Frame(win,bg=ui.CARD,padx=20,pady=16)
  body.pack(fill='both',expand=True)
  ui.label(body,'统一管理数据文件、策略文件夹与安全策略文件夹；程序不内设默认路径，会自动记忆上次打开的位置。',13,ui.SOFT,anchor='w').pack(fill='x',pady=(0,12))

  cur_data=self.dataset['path'] if self.dataset else self.settings.get('database','')
  data_var=self.tk.StringVar(value=cur_data or '未选择')
  strat_var=self.tk.StringVar(value=self.strategy_folder.get().strip() or '未选择')
  safety_var=self.tk.StringVar(value=self.safety_folder.get().strip() or '未选择（使用内置默认）')
  note_var=self.tk.StringVar(value='点击右侧“选择…”切换路径，或点击圆形箭头刷新对应项。')

  def _add_row(title,var,on_pick,on_refresh,tip):
   row=self.tk.Frame(body,bg=ui.CARD)
   row.pack(fill='x',pady=7)
   ui.label(row,title,14,ui.TEXT,True,width=11,anchor='w').pack(side='left',padx=(0,8))
   ui.refresh_button(row,on_refresh,tip=tip,side='right',padx=(6,0))
   ui.button(row,'选择…',on_pick,'Compact.','right',width=7,gap=4)
   entry=self.tk.Entry(row,textvariable=var,state='readonly',readonlybackground=ui.FIELD,fg=ui.TEXT,
    font=ui.font(13),relief='flat',highlightthickness=1,highlightbackground=ui.LINE,highlightcolor=ui.CYAN)
   entry.pack(side='left',fill='x',expand=True,ipady=5,padx=(0,6))
   return row

  def _pick_data():
   current=self.dataset['path'] if self.dataset else self.settings.get('database','')
   init=_initial_dir_for(current,self.settings.get('last_data_dir',''),is_file=True)
   kw=dict(parent=win,title='选择数据文件',filetypes=[('BTC采集数据','*.sqlite *.db *.sqlite3 *.csv'),('所有文件','*.*')])
   if init:kw['initialdir']=init
   path=filedialog.askopenfilename(**kw)
   if not path:return
   self.settings['last_data_dir']=str(Path(path).parent)
   if Path(path).suffix.lower()!='.csv':
    self.settings['database']=path
   self.save_settings()
   data_var.set(path)
   note_var.set('正在加载数据文件…')
   self.load(path)

  def _refresh_data():
   current=self.dataset['path'] if self.dataset else self.settings.get('database','').strip()
   if current and Path(current).is_file():
    data_var.set(current)
    note_var.set('正在刷新数据文件…')
    self.load(current)
   else:
    note_var.set('请先选择有效的数据文件')

  def _pick_strategy():
   init=_initial_dir_for(self.strategy_folder.get().strip(),self.settings.get('last_strategy_dir',''))
   kw=dict(parent=win,title='选择策略文件夹')
   if init:kw['initialdir']=init
   folder=filedialog.askdirectory(**kw)
   if not folder:return
   self.strategy_folder.set(folder)
   self.settings['strategy_folder']=folder
   self.settings['last_strategy_dir']=folder
   strat_var.set(folder)
   if self.reload_strategies(quiet=False):
    note_var.set('已加载 %d 个交易策略'%len(self.settings['profiles']))
   else:
    note_var.set('策略文件夹加载失败，请检查文件错误提示')

  def _refresh_strategy():
   folder=self.strategy_folder.get().strip()
   if not folder:
    note_var.set('请先选择策略文件夹');return
   if self.reload_strategies(quiet=False):
    note_var.set('已刷新策略文件夹：%d 个交易策略'%len(self.settings['profiles']))
   else:
    note_var.set('策略文件夹刷新失败，请检查文件错误提示')

  def _pick_safety():
   init=_initial_dir_for(self.safety_folder.get().strip(),self.settings.get('last_safety_dir',''))
   kw=dict(parent=win,title='选择安全策略文件夹')
   if init:kw['initialdir']=init
   folder=filedialog.askdirectory(**kw)
   if not folder:return
   self.safety_folder.set(folder)
   self.settings['safety_folder']=folder
   self.settings['last_safety_dir']=folder
   self.settings['safety_policy_file']=''
   self.settings['safety_policy_path']=''
   safety_var.set(folder)
   chosen=self.refresh_safety_policies()
   try:
    load_safety(self.strategy_folder.get(),self.settings,safety_file=chosen['path'] or None)
    self.save_settings()
    count=len([x for x in self.safety_policies if x['file']])
    note_var.set('已识别 %d 个安全策略文件'%count if count else '未找到自定义安全策略，使用内置默认')
    if not self.backtest_active():
     self.status.set('已更新安全策略目录；当前回测安全策略：'+self.settings.get('_safety_name','内置默认'))
     if self.cache:self.desk_status.set('显示上次回测')
   except Exception as error:
    note_var.set('安全策略加载失败：'+str(error))

  def _refresh_safety():
   folder=self.safety_folder.get().strip()
   if not folder:
    note_var.set('请先选择安全策略文件夹');return
   chosen=self.refresh_safety_policies()
   try:
    load_safety(self.strategy_folder.get(),self.settings,safety_file=chosen['path'] or None)
    self.save_settings()
    count=len([x for x in self.safety_policies if x['file']])
    note_var.set('已刷新安全策略目录：%d 个文件'%count if count else '目录内未找到 .py 安全策略，使用内置默认')
    if not self.backtest_active():
     self.status.set('已刷新安全策略；当前回测安全策略：'+self.settings.get('_safety_name','内置默认'))
   except Exception as error:
    note_var.set('安全策略刷新失败：'+str(error))

  _add_row('数据文件路径',data_var,_pick_data,_refresh_data,'刷新当前数据文件')
  _add_row('策略文件路径',strat_var,_pick_strategy,_refresh_strategy,'重新读取策略文件')
  _add_row('安全策略路径',safety_var,_pick_safety,_refresh_safety,'重新读取安全策略文件')

  self.tk.Frame(win,bg=ui.LINE,height=1).pack(fill='x')
  footer=self.tk.Frame(win,bg=ui.CARD,padx=20,pady=12)
  footer.pack(fill='x')
  ui.label(footer,var=note_var,size=13,color=ui.CYAN,anchor='w',width=1).pack(side='left',fill='x',expand=True,padx=(0,12))
  def _close():
   self._file_picker_window=None
   if win.winfo_exists():win.destroy()
  ui.button(footer,'完成',_close,'Accent.','right',width=9)
  win.protocol('WM_DELETE_WINDOW',_close)
  win.bind('<Escape>',lambda _: _close())
  win.update_idletasks()
  w=max(760,win.winfo_reqwidth())
  h=win.winfo_reqheight()
  x=self.root.winfo_rootx()+(self.root.winfo_width()-w)//2
  y=self.root.winfo_rooty()+(self.root.winfo_height()-h)//2
  win.geometry(f'{w}x{h}+{max(0,x)}+{max(0,y)}')
  win.grab_set()
  return win

 def rebuild_backtest_selector(self,profiles,initial=False):
  names=[p['name'] for p in profiles]
  if hasattr(self,'chart_strategy_box'):self.chart_strategy_box['values']=names
  if initial:
   configured=self.settings.get('backtest_selected')
   selected=set(names if configured is None else configured)
  else:
   old_names=set(self.backtest_selection)
   selected={name for name,var in self.backtest_selection.items() if var.get()}
   if old_names and selected==old_names:selected=set(names)
  self.backtest_selection={}
  for name in names:
   variable=self.tk.BooleanVar(master=self.root,value=name in selected)
   self.backtest_selection[name]=variable
  self.update_backtest_selection_label()
  if self.strategy_selector_window is not None and self.strategy_selector_window.winfo_exists():self.populate_strategy_selector()

 def open_strategy_selector(self):
  from quant_ui import dialogs as messagebox
  if not self.settings.get('profiles'):
   messagebox.showinfo('尚未选择策略文件夹','请先点击“文件选择”设置策略文件路径。');return
  selector=getattr(self,'strategy_selector',None)
  if selector is not None and selector.exists():selector.lift();return
  self.strategy_selector=StrategySelector(self.root,self.settings['profiles'],self.backtest_selection,
   on_change=self.selector_changed,title='历史模拟 · 选择策略',on_close=self._selector_closed)
  self.strategy_selector_window=self.strategy_selector.window

 def selector_changed(self,name=None):
  if name:self.strategy_check_changed(name)
  else:self.backtest_selection_changed()

 def _selector_closed(self):
  self.strategy_selector=None;self.strategy_selector_window=None;self.strategy_selector_body=None

 def populate_strategy_selector(self):
  selector=getattr(self,'strategy_selector',None)
  if selector is not None and selector.exists():selector.replace_profiles(self.settings['profiles'],self.backtest_selection)

 def close_strategy_selector(self):
  selector=getattr(self,'strategy_selector',None)
  if selector is not None:selector.close()

 def strategy_check_changed(self,name):
  if not self.cache:self.strategy.set(name)
  self.backtest_selection_changed();self.show_result()

 def selected_backtest_names(self):
  return [name for name,var in self.backtest_selection.items() if var.get()]

 def update_backtest_selection_label(self):
  if not self.backtest_selection:
   self.strategy_select_button.configure(text='未选策略    ▾');return
  count=len(self.selected_backtest_names())
  self.strategy_select_button.configure(text=('全部策略' if count and count==len(self.backtest_selection) else '已选 %d 项'%count)+'    ▾')

 def backtest_selection_changed(self):
  self.update_backtest_selection_label();self.settings['backtest_selected']=self.selected_backtest_names();self.save_settings()
  if self.cache and not self.backtest_active():self.desk_status.set('显示上次回测')

 def set_all_backtest_strategies(self,value):
  for variable in self.backtest_selection.values():variable.set(bool(value))
  self.backtest_selection_changed()

 def refresh_safety_policies(self):
  folder=self.safety_folder.get().strip()
  self.settings['safety_folder']=folder
  items=discover_safety_policies(folder)
  self.safety_policies=items
  names=[item['name'] for item in items]
  if hasattr(self,'safety_policy_box'):
   self.safety_policy_box['values']=names
  saved_file=self.settings.get('safety_policy_file','')
  chosen=next((item for item in items if item['file']==saved_file),items[0])
  self.safety_policy_label.set(chosen['name'])
  self.settings['safety_policy_file']=chosen['file']
  self.settings['safety_policy_path']=chosen['path']
  return chosen

 def on_safety_policy_changed(self,event=None):
  from quant_ui import dialogs as messagebox
  selected_name=self.safety_policy_label.get()
  chosen=next((item for item in self.safety_policies if item['name']==selected_name),None)
  if chosen is None:return
  self.settings['safety_policy_file']=chosen['file']
  self.settings['safety_policy_path']=chosen['path']
  try:
   load_safety(self.strategy_folder.get(),self.settings,safety_file=chosen['path'] or None)
   self.save_settings()
   if not self.backtest_active():
    self.status.set('已切换回测安全策略：'+self.settings.get('_safety_name',chosen['name']))
    if self.cache:self.desk_status.set('显示上次回测')
  except Exception as error:
   if not self.backtest_active():self.status.set('安全策略加载失败：'+str(error))
   messagebox.showerror('安全策略错误',str(error))

 def reload_strategies(self,quiet=False):
  from quant_ui import dialogs as messagebox
  try:
   folder=self.strategy_folder.get().strip()
   chosen=self.refresh_safety_policies()
   load_safety(folder,self.settings,safety_file=chosen['path'] or None)
   if not folder:
    self.settings['profiles']=[];self.settings['strategy_folder']=''
    self.rebuild_backtest_selector([])
    if hasattr(self,'live_panel'):self.live_panel.refresh_profiles()
    if hasattr(self,'real_panel'):self.real_panel.refresh_profiles()
    self.save_settings();self.show_result()
    if not self.backtest_active():
     self.status.set('尚未选择策略文件夹，请点击“文件选择”设置数据、策略与安全策略路径。')
    return True
   profiles=load_strategy_folder(folder,self.settings)
   self.settings['profiles']=profiles;self.settings['strategy_folder']=folder
   self.rebuild_backtest_selector(profiles)
   if profiles and self.strategy.get() not in self.cache and self.strategy.get() not in [p['name'] for p in profiles]:self.strategy.set(profiles[0]['name'])
   if hasattr(self,'live_panel'):self.live_panel.refresh_profiles()
   if hasattr(self,'real_panel'):self.real_panel.refresh_profiles()
   self.save_settings();self.show_result()
   if self.backtest_active():return True
   self.status.set('已识别%s个交易策略；当前回测安全策略：%s'%(len(profiles),self.settings.get('_safety_name','内置默认')))
   if self.cache:self.desk_status.set('显示上次回测')
   return True
  except Exception as error:
   if not self.backtest_active():self.status.set('策略加载失败：'+str(error))
   if not quiet:messagebox.showerror('策略文件错误',str(error))
   return False

 def save_live_selection(self,names):
  self.settings['live_selected']=list(names);self.save_settings()

 def save_settings(self):
  try:CONFIG.write_text(json.dumps(self.settings,ensure_ascii=False,indent=2),encoding='utf-8')
  except OSError:pass

 def backtest(self):
  from tkinter import filedialog
  from quant_ui import dialogs as messagebox
  if self.backtest_active() or self.loading_dataset or self.exporting:return
  if not self.dataset:messagebox.showinfo('先打开数据','请点击“文件选择”选择数据文件，或直接拖入采集数据库。');return
  if not self.strategy_folder.get().strip():messagebox.showinfo('未设置策略文件夹','请先点击“文件选择”设置策略文件路径。');return
  if self.dataset['kind']!='sqlite':messagebox.showinfo('缺少完整盘口','CSV可以看曲线；策略模拟需要采集器保存的SQLite数据库。');return
  try:range_start,range_end=self.parse_backtest_range()
  except ValueError as error:messagebox.showerror('回测时间段无效',str(error));return
  self.settings['backtest_range_start']=self.backtest_range_start.get().strip();self.settings['backtest_range_end']=self.backtest_range_end.get().strip();self.save_settings()
  if not self.reload_strategies():return
  selected=set(self.selected_backtest_names())
  if not selected:messagebox.showinfo('未选择策略','请先在“策略”窗口中至少勾选一个策略。');return
  c=copy.deepcopy(self.settings);profiles=[p for p in c['profiles'] if p['name'] in selected];c['profiles']=profiles
  c.update(database=self.dataset['path'],output=str(Path(self.dataset['path']).parent/'simulation_results'),day='',beijing_hours=[],coverage_mode='window')
  if range_start is None:
   c.pop('_range_start_ms',None);c.pop('_range_end_ms',None)
  else:
   c['_range_start_ms']=int(range_start*1000);c['_range_end_ms']=int(range_end*1000)
  # Freeze the source and provenance before the worker starts. A folder reload
  # must never put a newer version of a strategy into an older report.
  sources=[];frozen_sources={};frozen_safety_source=None
  try:
   for p in profiles:
    source=Path(p['_source_file'])
    code=source.read_text(encoding='utf-8-sig')
    if hashlib.sha256(code.encode()).hexdigest()!=p['_source_sha256']:
     raise ValueError(source.name+' 在读取时已改变，请再次点击回测。')
    frozen_sources[p['_source_file']]=code
    sources.append((source.name,code.encode('utf-8')))
   for name in ('_template_v2.py','_STRATEGY_API.md'):
    source=Path(self.strategy_folder.get())/name
    if source.is_file():sources.append((name,source.read_bytes()))
   if c.get('_safety_source_sha256') and c.get('_safety_file'):
    sf=Path(c['_safety_file'])
    scode=sf.read_text(encoding='utf-8-sig')
    if hashlib.sha256(scode.encode('utf-8')).hexdigest()!=c['_safety_source_sha256']:
     raise ValueError(sf.name+' 在读取时已改变，请再次点击回测。')
    frozen_safety_source=scode
    sources.append(('安全策略/'+sf.name,scode.encode('utf-8')))
  except (OSError,ValueError) as error:
   messagebox.showerror('无法保存策略版本',str(error));return
  report=dict(database=c['database'],start=self.backtest_range_start.get(),end=self.backtest_range_end.get(),sources=sources,
   safety_policy=c.get('_safety_name',''),safety_policy_file=c.get('_safety_file',''))
  previous={Path(r['output']) for r in self.cache.values() if not r.get('imported') and r.get('output')}
  self.cache.clear();self.clear_view_indexes();self.summary_period.set('全部')
  self.show_result()
  self.summary_period_box.configure(state='disabled')
  self.performance_board.series.set('全部系列')
  self.performance_board.update([],'准备回测｜正在检查数据库和时间范围')
  self.notebook.select(self.calculation_tab)
  self.backtest_generation+=1;task_id=self.backtest_generation
  cancel_event=threading.Event();pause_event=threading.Event();control={'cancel':cancel_event,'pause':pause_event,'partial':None}
  # Keep callbacks local to this run. Only the matching source text goes to child processes.
  control['callbacks']=tuple({k:v for k,v in registry.items() if k in selected} for registry in (STRATEGY_SIGNALS,STRATEGY_EXITS,STRATEGY_SIZERS))
  control['frozen_sources']=frozen_sources
  if frozen_safety_source is not None:control['frozen_safety_source']=frozen_safety_source
  control['defer_publish']=True
  self.backtest_cancel_event=cancel_event;self.backtest_pause_event=pause_event
  self.update_run_controls()
  range_label='全部时间' if range_start is None else '%s 至 %s'%(self.backtest_range_start.get(),self.backtest_range_end.get())
  self.set_progress('indeterminate','正在回测 %s 个策略｜%s…'%(len(profiles),range_label))
  self.desk_status.set('准备回测')
  def worker():
   try:
    discard_previous_reports(c['database'],previous)
    summary,out=run_backtest(c,lambda msg:self.events.put(('backtest_progress',(task_id,msg))),control,
     on_live_update=lambda rows,done,total,workers:self.events.put(('calculation_rows',(task_id,rows,done,total,workers))))
    trades=[]
    with (out/'trades.csv').open(encoding='utf-8-sig',newline='') as f:
     for trade in display_trades(f):
      if cancel_event.is_set():raise BacktestCancelled()
      trades.append(trade)
    self.events.put(('backtested_multi',(task_id,summary,out,trades,report,control['daily_counts'])))
   except Exception as error:
    discard_partial_report(control.get('partial'))
    if isinstance(error,BacktestCancelled):self.events.put(('backtest_cancelled',task_id))
    else:self.events.put(('backtest_error',(task_id,str(error))))
  # Normalize the multi-profile keys in one main-thread queue delivery.
  threading.Thread(target=worker,daemon=True).start()

 def display_lines(self,keys,width):
  # The worker only reads plot samples. All Tk operations stay on the main thread.
  key=(id(self.dataset),self.start,self.end,width,keys)
  if getattr(self,'_line_key',None)==key:return self._line_data
  running=getattr(self,'_line_task',None)
  if running:
   if running[0]!=key:running[1].set()
   return None
  rows,times=self.dataset['rows'],self.plot_times
  args=(rows,times,self.start,self.end,width,keys,threading.Event())
  if bisect.bisect_right(times,self.end)-bisect.bisect_left(times,self.start)<8000:
   self._line_data=chart_lines(*args)
   self._line_key=key
   return self._line_data
  completed=queue.Queue()
  self._line_task=(key,args[-1],completed)
  def reduce_view():
   try:completed.put(chart_lines(*args))
   except Exception as error:completed.put(error)
  self.canvas.delete('refreshing')
  self.canvas.create_text(12,14,text='正在绘制行情…',anchor='w',fill='#2563eb',tags='refreshing')
  threading.Thread(target=reduce_view,daemon=True).start()
  self.root.after(25,self.finish_lines)
  return None

 def finish_lines(self):
  key,cancelled,completed=self._line_task
  try:lines=completed.get_nowait()
  except queue.Empty:
   self.root.after(25,self.finish_lines)
   return
  self._line_task=None
  self.canvas.delete('refreshing')
  if isinstance(lines,Exception) and not cancelled.is_set():
   self.cursor.set('行情绘制失败：'+str(lines))
   return
  if lines is not None and not cancelled.is_set() and key[0]==id(self.dataset):
   self._line_key,self._line_data=key,lines
  self.draw()

 def draw(self):
  if not hasattr(self,'canvas') or getattr(self,'_draw_job',None) is not None:return
  self._draw_job=self.root.after(35,self.paint_chart)

 def paint_chart(self):
  self._draw_job=None
  if not self.canvas.winfo_ismapped():return
  c=self.canvas;w=c.winfo_width();height=c.winfo_height()
  if w<200 or height<200:return
  if not self.dataset:
   c.delete('all')
   self.marker_tooltips={}
   c.create_text(w/2,height/2,text='将 BTC 采集数据库拖到这里\n或点击右上角“文件选择”\n\n自动识别时间 · 小时/天/周切换 · 策略比较',justify='center',font=('Microsoft YaHei',18),fill='#aac1dc');return
  span=max(1,self.end-self.start);left,right=78,w-22;pw=right-left
  top=26
  result=self.cache.get(self.strategy.get())
  valid_result=self.matches_chart(result)
  btc_definition=('BTC价格：参考价绿 / 现货灰 / 目标黄虚线',[('reference_price','#26eaca',None),('spot_price','#9aa3b0',None),('target_price','#c68a17',(4,3))],False)
  definitions=[btc_definition] if self.period.get()=='全部时间' else [btc_definition,('预测份额报价：涨绿 / 跌红；买入实线 / 卖出虚线',[('up_ask','#26eaca',None),('up_bid','#26eaca',(4,3)),('down_ask','#ff7188',None),('down_bid','#ff7188',(4,3))],True)]
  keys=tuple(key for _,series,_ in definitions for key,_,_ in series)
  lines=self.display_lines(keys,pw)
  if lines is None:return
  c.delete('all')
  self.marker_tooltips={}
  available=max(80,height-top-28)
  weights=[1.0] if len(definitions)==1 else [.62,.38]
  self.plot_axes=[];offset=0
  for idx,(label,series,prob) in enumerate(definitions):
   panel=available*weights[idx];y0=top+offset;y1=y0+panel-30;offset+=panel
   c.create_text(left,y0-12,text=label,anchor='w',fill='#c4d6ea',font=('Microsoft YaHei',10))
   vals=[v for key,_,_ in series for segment in lines[key] for _,v in segment] if not prob else []
   lo,hi=(0.,1.) if prob else (min(vals),max(vals)) if vals else (0.,1.)
   if lo==hi:lo-=1;hi+=1
   if not prob:pad=(hi-lo)*.08;lo-=pad;hi+=pad
   xp=lambda t:left+(t-self.start)/span*pw
   yp=lambda v:y1-(v-lo)/(hi-lo)*(y1-y0)
   self.plot_axes.append((y0,y1,xp,yp))
   for j in range(5):
    v=lo+(hi-lo)*j/4;y=yp(v);c.create_line(left,y,right,y,fill='#203a51');c.create_text(left-7,y,text=('%.0f%%'%(v*100) if prob else '%.2f'%v),anchor='e',fill='#abc3df',font=('Consolas',9))
   # Every five minutes when zoomed in; thin boundary lines at wider scales.
   step=300*max(1,math.ceil(span/300/150));boundary=math.ceil(self.start/step)*step
   for t in range(int(boundary),int(self.end)+1,int(step)):c.create_line(xp(t),y0,xp(t),y1,fill='#182e44',dash=(2,4))
   for key,color,dash in series:self.draw_series(lines[key],color,dash,xp,yp)
   if idx==0 and valid_result:
    for mark in self.strategy_marks(result):
     t=mark['time'];i=bisect.bisect_right(self.plot_times,t)-1
     if not self.start<=t<=self.end or i<0:continue
     row=self.dataset['rows'][i]
     if (row['round_id']!=mark['round_id'] and mark['kind']!='settlement') or t-row['_t']>2:continue
     v=row.get('reference_price')
     if v is None:continue
     x,y=xp(t),yp(v);kind=mark['kind']
     color='#3d97ff' if mark['side']=='up' else '#be8afa'
     if kind=='buy':
      item=c.create_polygon(*( (x,y-5,x-4,y+3,x+4,y+3) if mark['side']=='up' else (x,y+5,x-4,y-3,x+4,y-3) ),fill=color,outline='white')
     elif kind=='settlement':item=c.create_polygon(x,y-4,x-4,y,x,y+4,x+4,y,fill='#777',outline='white')
     else:item=c.create_rectangle(x-3,y-3,x+3,y+3,fill=color,outline='white')
     self.marker_tooltips[item]=mark['label']
  # A shared time axis labels dates as the selected range grows.
  for j in range(7):
   t=self.start+span*j/6;x=left+pw*j/6;label=local(t)[11:] if span<=86400 else local(t)[5:16]
   c.create_text(x,height-14,text=label,fill='#657588',font=('Consolas',9))

 def strategy_marks(self,result):
  cache_key=(str(result['output']),self.strategy.get())
  if not hasattr(self,'_marks_cache'):self._marks_cache={}
  if cache_key in self._marks_cache:return self._marks_cache[cache_key]
  marks=[]
  safe=''.join(ch for ch in self.strategy.get() if ch.isalnum() or ch in '_-')
  bundle_path=result['output']/'traces'/(safe+'.json');bundle=None
  if bundle_path.exists():
   try:bundle=json.loads(bundle_path.read_text(encoding='utf-8'))
   except (OSError,ValueError):bundle={}

  for trade in result['trades']:
   if not trade.get('entry_time') and not trade.get('exit_time'):continue
   r=self.dataset['rounds'].get(trade['round_id']);events=[]
   if r:
    safe=''.join(ch for ch in self.strategy.get() if ch.isalnum() or ch in '_-')
    if bundle is not None:events=bundle.get(str(int(r['start'])),[])
    else:
     path=result['output']/'traces'/safe/(str(int(r['start']))+'.json')
     try:events=json.loads(path.read_text(encoding='utf-8'))
     except (OSError,ValueError):events=[]
   marks.extend(trade_event_marks(trade,events,self.strategy.get()))
  self._marks_cache[cache_key]=marks
  return marks

 def draw_series(self,segments,color,dash,xp,yp):
  for segment in segments:
   points=[]
   for t,v in segment:points.extend((xp(t),yp(v)))
   if len(points)>=4:self.canvas.create_line(*points,fill=color,width=1.4,dash=dash)
   elif points:self.canvas.create_oval(points[0]-1,points[1]-1,points[0]+1,points[1]+1,fill=color,outline='')

 def hover(self,e):
  current=self.canvas.find_withtag('current')
  if current and current[0] in getattr(self,'marker_tooltips',{}):
   self.cursor.set(self.marker_tooltips[current[0]]);return
  if not self.dataset or not hasattr(self,'plot_times'):return
  span=self.end-self.start;t=self.start+(e.x-78)/max(1,self.canvas.winfo_width()-100)*span;i=bisect.bisect_left(self.plot_times,t)
  if i>=len(self.plot_times):return
  r=self.dataset['rows'][i]
  def f(k):return '缺失' if r.get(k) is None else '%.4f'%r[k]
  if self.period.get()=='全部时间':
   self.cursor.set(local(r['_t'])+'｜目标 '+f('target_price')+'｜参考 '+f('reference_price')+'｜现货 '+f('spot_price'))
  else:
   self.cursor.set(local(r['_t'])+'｜目标 '+f('target_price')+'｜参考 '+f('reference_price')+'｜买涨 '+f('up_ask')+' / 卖涨 '+f('up_bid')+'｜买跌 '+f('down_ask')+' / 卖跌 '+f('down_bid'))

 def build_inapp_tabs(self):
  tk,ttk=self.tk,self.ttk
  self.summary_tab=ttk.Frame(self.notebook,padding=10)
  self.calculation_tab=self.summary_tab
  self.notebook.add(self.summary_tab,text='收益汇总 / 动态排名')
  self.inapp_info=tk.StringVar()
  self.performance_board=PerformanceBoard(self.summary_tab,tk,ttk,self.open_ranked_strategy,on_select=self.show_strategy_days,period=self.summary_period)
  self.summary_period_box=self.performance_board.period_picker
  self.summary_period_box.bind('<<ComboboxSelected>>',self.summary_period_changed)
  self.performance_board.on_date_open=self.open_daily_records
  self.performance_board.frame.pack(fill='both',expand=True)
  self.summary_tree=self.performance_board.tree
  self.summary_tree.bind('<<TreeviewSelect>>',self.remember_ranked_strategy,add='+')
  self.trade_tab=ttk.Frame(self.notebook,padding=10);self.notebook.add(self.trade_tab,text='逐局交易记录')
  trade_bar=ttk.Frame(self.trade_tab);trade_bar.pack(fill='x',pady=(0,8))
  ttk.Label(trade_bar,text='策略').pack(side='left')
  self.record_strategy=ttk.Combobox(trade_bar,textvariable=self.strategy,state='readonly',width=29)
  self.record_strategy.pack(side='left',padx=(5,14))
  self.record_strategy.bind('<<ComboboxSelected>>',lambda event:self.show_result())
  self._record_result=None
  self._records_dirty=False
  self.record_day=tk.StringVar()
  ttk.Label(trade_bar,text='成交日期').pack(side='left')
  self.record_dates=ttk.Combobox(trade_bar,textvariable=self.record_day,state='readonly',width=12)
  self.record_dates.pack(side='left',padx=5)
  self.record_dates.bind('<<ComboboxSelected>>',lambda event:self.display_day(True))
  ttk.Button(trade_bar,text='返回收益日历',command=self.return_to_calendar,style='Compact.TButton').pack(side='right')
  self.record_split=ttk.Panedwindow(self.trade_tab,orient='horizontal')
  self.record_split.pack(fill='both',expand=True)
  rounds=ttk.Frame(self.record_split,padding=(0,0,7,0))
  fills=ttk.Frame(self.record_split,padding=(7,0,0,0))
  self.record_split.add(rounds,weight=3)
  self.record_split.add(fills,weight=2)
  self.record_split.bind('<Map>',self.place_record_sash)
  page_bar=ttk.Frame(rounds)
  page_bar.pack(fill='x',pady=(0,5))
  ttk.Label(page_bar,text='逐局记录',font=('Microsoft YaHei UI',10,'bold')).pack(side='left')
  self.fill_summary=tk.StringVar(value='当日逐笔成交')
  ttk.Label(fills,textvariable=self.fill_summary,font=('Microsoft YaHei UI',10,'bold')).pack(fill='x',pady=(0,6))
  self.fill_tree=self.make_tree(fills,('time','side','pnl','fees','reason'),['时间','方向','净盈亏(U)','手续费(U)','状态/原因'],[84,56,100,95,134])
  self.fill_tree.tag_configure('gain',foreground='#047857')
  self.fill_tree.tag_configure('loss',foreground='#ff7188')
  self.fill_tree.bind('<<TreeviewSelect>>',self.fill_selected)
  cols=('round','start','side','entry','exit','cost','returned','fees','pnl','status','reason')
  self.trade_tree=self.make_tree(rounds,cols,['局号','本局开始','方向','入场时间','出场时间','投入','卖回/兑付','手续费(U)','净盈亏(已扣费)','状态','退出/跳过原因'],[210,145,60,145,145,70,90,95,110,100,180])
  self.trade_tree.configure(displaycolumns=('start','side','pnl','cost','returned','fees','status','reason','entry','exit','round'))
  self.trade_pages=PagedRows(self.trade_tree,page_bar,self.round_values)
  self.trade_tree.bind('<<TreeviewSelect>>',self.round_selected)
  self.trade_tree.bind('<Double-1>',self.open_trade_chart)
  self.fill_tree.bind('<Double-1>',self.open_trade_chart)
  self.notebook.bind('<<NotebookTabChanged>>',self.display_page,add='+')

 def make_tree(self,parent,columns,labels,widths):
  ttk=self.ttk;frame=ttk.Frame(parent);frame.pack(fill='both',expand=True)
  tree=ttk.Treeview(frame,columns=columns,show='headings',selectmode='browse')
  for key,label,width in zip(columns,labels,widths):tree.heading(key,text=label);tree.column(key,width=width,minwidth=55,stretch=key in ('strategy','reason','round'))
  vertical=ttk.Scrollbar(frame,orient='vertical',command=tree.yview);horizontal=ttk.Scrollbar(frame,orient='horizontal',command=tree.xview)
  tree.configure(yscrollcommand=vertical.set,xscrollcommand=horizontal.set);tree.grid(row=0,column=0,sticky='nsew');vertical.grid(row=0,column=1,sticky='ns');horizontal.grid(row=1,column=0,sticky='ew');frame.rowconfigure(0,weight=1);frame.columnconfigure(0,weight=1)
  return tree

 def display_num(self,value):
  if value in (None,'','None'):return '—'
  try:return '%.4f'%float(value)
  except (ValueError,TypeError):return str(value)

 def refresh_inapp(self):
  if not hasattr(self,'summary_tree'):return
  self.summary_period_box.configure(state='disabled' if self.backtest_active() else 'readonly')
  names=list(self.cache) or [p['name'] for p in self.settings['profiles']]
  if hasattr(self,'chart_strategy_box'):self.chart_strategy_box['values']=names
  if names!=getattr(self,'_record_names',None):
   self.record_strategy['values']=names
   self._record_names=names
  if not self.backtest_active():
   rows=[]
   for name,r in self.cache.items():
    summary=self.summary_for_result(r);total=summary['eligible_complete_rounds']+summary['excluded_incomplete_rounds']
    closed=summary.get('closed_rounds',0)
    rows.append(dict(summary,strategy=name,win_rate=summary.get('winning_rounds',0)/closed if closed else None,done_rounds=total,total_rounds=total))
   title='暂无回测结果'
   if rows:
    source=next(iter(self.cache.values())).get('report',{})
    db=Path(source.get('database') or '').name
    title='上次回测  ·  '+(db or '导入的结果')+'  ·  '+((source['start']+' 至 '+source['end']) if source.get('start') and source.get('end') else '全部时间')
   self.performance_board.update(rows,title)
  result=self.cache.get(self.strategy.get())
  if result:
   self.inapp_info.set(self.metrics.get())
  else:
   result=None
   self.inapp_info.set('当前策略还没有回测结果。请点击“开始回测”。')
  if result is not getattr(self,'_record_result',None):
   self._record_result=result
   self._records_dirty=True
   self._shown_fills=None
   dates=sorted(set(self.coverage_by_date(result))|set(self.trades_by_date(result)),reverse=True) if result else []
   self.record_dates['values']=dates
   if self.record_day.get() not in dates:self.record_day.set(dates[0] if dates else '')
   if not result:
    self.trade_pages.set_rows(())
    self.display_day()
  self.display_page()

 def place_record_sash(self,event):
  if self.record_split.winfo_width()>500:
   self.record_split.sashpos(0,int(self.record_split.winfo_width()*.58))
   self.record_split.unbind('<Map>')

 def round_values(self,t):
  side={'up':'涨','down':'跌'}.get(t['side'],'—')
  return [t['round_id'],t['start'],side,t['entry_time'],t['exit_time'],self.display_num(t['cost']),
          self.display_num(t['returned']),self.display_num(t.get('fees_usdt')),self.display_num(t['pnl']),'closed' if t['status']=='closed_with_gap' else t['status'],t['reason']]

 def remember_ranked_strategy(self,event):
  if self.notebook.select()==str(self.summary_tab):
   self._rank_choice=next(iter(self.summary_tree.selection()),None)

 def display_page(self,event=None):
  if event is not None:
   chosen=getattr(self,'_rank_choice',None)
   self._rank_choice=None
   if self.notebook.select()==str(self.trade_tab) and chosen in self.cache and chosen!=self.strategy.get():
    self.strategy.set(chosen)
    self.show_result()
    return
  result=getattr(self,'_record_result',None)
  if not result:return
  tab=self.notebook.select()
  if tab==str(self.trade_tab) and self._records_dirty:
   self._records_dirty=False
   self.trade_pages.set_rows(result['trades'])
   self.display_day(True)

 def open_daily_records(self,name,day):
  if self.backtest_active() or name not in self.cache:return
  self._rank_choice=None
  self.strategy.set(name)
  self.record_day.set(day)
  self.show_result()
  self._records_dirty=True
  self.notebook.select(self.trade_tab)
  self.display_page()

 def return_to_calendar(self):
  board=self.performance_board
  name=self.strategy.get()
  if name in board.rows:
   if not board.tree.exists(name):
    board.series.set('全部系列')
    board._render()
   board.tree.selection_set(name)
   board.tree.see(name)
   self.show_strategy_days(name)
   day=self.record_day.get()
   if day in board.days:
    board.calendar.month=datetime.strptime(day,'%Y-%m-%d').date().replace(day=1)
    board.calendar.selected=day
    board.calendar.follow_latest=False
    board.calendar.update_header()
    board._day_selected()
  self.notebook.select(self.summary_tab)

 def display_day(self,reveal=False):
  result=self._record_result
  day=self.record_day.get()
  if not result or not day:
   self.fill_tree.delete(*self.fill_tree.get_children())
   self.fill_summary.set('当日逐笔成交 · 暂无结果')
   return
  if '_record_index' not in result:
   result['_record_index']={t['round_id']:i for i,t in enumerate(result['trades'])}
  records=self.trades_by_date(result).get(day,[])
  if self._shown_fills!=day:
   self._shown_fills=day
   self.fill_tree.delete(*self.fill_tree.get_children())
   summary=self.summary_for_result(result,day)
   net=self.performance_board._fmt(summary.get('known_net_profit'),True)
   count=0
   for trade in records:
    if float(trade.get('cost') or 0)<=0:continue
    count+=1
    stamp=trade.get('exit_time') or trade.get('entry_time') or trade.get('start','')
    side={'up':'涨','down':'跌'}.get(trade['side'],'—')
    value=float(trade.get('pnl') or 0)
    tag='gain' if value>0 else 'loss' if value<0 else ''
    self.fill_tree.insert('','end',iid=str(result['_record_index'][trade['round_id']]),
        values=[stamp[-8:],side,self.display_num(trade['pnl']),self.display_num(trade.get('fees_usdt')),
                trade.get('reason') or trade['status']],tags=(tag,) if tag else ())
   self.fill_summary.set(f'当日成交 {count} 笔   ·   净收益 {net} U')
   self.fill_tree.yview_moveto(0)
  if reveal:
   if records:self.trade_pages.reveal(result['_record_index'][records[0]['round_id']])
   else:self.trade_tree.selection_remove(*self.trade_tree.selection())

 def round_selected(self,event=None):
  selected=self.trade_tree.selection()
  if not selected or not self._record_result or self._records_dirty:return
  index=selected[0]
  day=self.trade_pages.rows[int(index)]['start'][:10]
  if day!=self.record_day.get():
   self.record_day.set(day)
   self.display_day()
  if self.fill_tree.exists(index):
   if self.fill_tree.selection()!=selected:self.fill_tree.selection_set(index)
   self.fill_tree.see(index)
  elif self.fill_tree.selection():
   self.fill_tree.selection_remove(*self.fill_tree.selection())

 def fill_selected(self,event=None):
  selected=self.fill_tree.selection()
  if selected and selected!=self.trade_tree.selection() and not self._records_dirty:
   self.trade_pages.reveal(int(selected[0]))

 def open_trade_chart(self,event):
  index=event.widget.identify_row(event.y)
  if index and self._record_result:
   if not self.matches_chart(self._record_result):
    self.status.set('请打开上次回测的原数据库查看成交标记。');return
   self.show_single_round(self.parse_time(self.trade_pages.rows[int(index)]['start']))
   self.notebook.select(self.chart_tab)


 def install_drop(self):
  if sys.platform!='win32':return
  # Native Windows WM_DROPFILES; no pip dependency and no fixed working directory.
  try:
   import ctypes
   from ctypes import wintypes
   self.root.update_idletasks();user=ctypes.windll.user32;shell=ctypes.windll.shell32
   user.GetParent.argtypes=[wintypes.HWND];user.GetParent.restype=wintypes.HWND
   hwnd=user.GetParent(self.root.winfo_id()) or self.root.winfo_id()
   WPARAM=ctypes.c_size_t;LPARAM=ctypes.c_ssize_t;LRESULT=ctypes.c_ssize_t
   WNDPROC=ctypes.WINFUNCTYPE(LRESULT,wintypes.HWND,wintypes.UINT,WPARAM,LPARAM)
   setter=user.SetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p)==8 else user.SetWindowLongW
   setter.argtypes=[wintypes.HWND,ctypes.c_int,ctypes.c_void_p];setter.restype=ctypes.c_void_p
   user.CallWindowProcW.argtypes=[ctypes.c_void_p,wintypes.HWND,wintypes.UINT,WPARAM,LPARAM];user.CallWindowProcW.restype=LRESULT
   shell.DragAcceptFiles.argtypes=[wintypes.HWND,wintypes.BOOL]
   shell.DragQueryFileW.argtypes=[wintypes.HANDLE,wintypes.UINT,wintypes.LPWSTR,wintypes.UINT];shell.DragQueryFileW.restype=wintypes.UINT
   shell.DragFinish.argtypes=[wintypes.HANDLE]
   old=[None]
   def callback(h,msg,wp,lp):
    if msg==0x233:
     try:
      count=shell.DragQueryFileW(wp,0xffffffff,None,0)
      if count:
       n=shell.DragQueryFileW(wp,0,None,0);buf=ctypes.create_unicode_buffer(n+1);shell.DragQueryFileW(wp,0,buf,n+1);self.events.put(('drop',buf.value))
     finally:shell.DragFinish(wp)
     return 0
    return user.CallWindowProcW(old[0],h,msg,wp,lp)
   proc=WNDPROC(callback);old[0]=setter(hwnd,-4,ctypes.cast(proc,ctypes.c_void_p));shell.DragAcceptFiles(hwnd,True)
   if not old[0]:raise OSError('Window procedure hook unavailable')
   self.drop_refs=(proc,old[0],setter,hwnd,shell)
  except Exception:
   self.status.set('原生拖放暂不可用；点击“文件选择”效果相同。')

 def close(self):
  if getattr(self,'_line_task',None):self._line_task[1].set()
  if self.backtest_active():
   self.backtest_cancel_event.set();self.backtest_pause_event.clear()
  if hasattr(self,'live_panel'):
   self.live_panel.close()
  if hasattr(self,'real_panel'):
   self.real_panel.close()
  if self.drop_refs:
   proc,old,setter,hwnd,shell=self.drop_refs
   try:
    shell.DragAcceptFiles(hwnd,False);setter(hwnd,-4,old)
   except Exception:pass
  self.root.destroy()


 def show_strategy_days(self,name):
  result=self.cache.get(name)
  if result and not self.backtest_active():
   if '_calendar' not in result:
    rows=[]
    for day in sorted(self.coverage_by_date(result),reverse=True):
     summary=self.summary_for_result(result,day)
     rows.append(dict(summary,day=day,note='按局开始日统计，点击日期查看逐笔成交'))
    result['_calendar']=rows
   self.performance_board.update_days(name,result['_calendar'])
  else:
   rows=self.performance_board.rows.get(name,{}).get('daily_rows',[])
   self.performance_board.update_days(name,rows)

 def open_ranked_strategy(self,name):
  if name in self.cache:
   if not self.matches_chart(self.cache[name]):
    self.status.set('请打开上次回测的原数据库查看成交标记。');return
   self.strategy.set(name);self.show_result();self.notebook.select(self.chart_tab)

 def update_calculation_view(self,rows,done,total,workers):
  self.summary_period_box.configure(state='disabled' if self.backtest_active() else 'readonly')
  self.performance_board.update(rows,'进度 %d/%d 局｜%d 个计算进程｜阶段排名 · 设置改动下次回测生效'%(done,total,workers))


 def finish_backtest(self,error=None,cancelled=False):
  self.backtest_cancel_event=self.backtest_pause_event=None
  self.update_run_controls()
  self.summary_period_box.configure(state='readonly')
  if cancelled or error is not None:
   self.show_result()
   if cancelled:
    self.set_progress('idle','已取消回测。');return
   from quant_ui import dialogs as messagebox
   self.performance_board.info.set('回测失败，请查看错误提示')
   self.set_progress('error','失败：'+error);messagebox.post('error','无法完成',error)

 def poll(self):
  # A single consumer keeps file events from swallowing worker completion events.
  latest_rows=None
  try:
   while True:
    action,data=self.events.get_nowait()
    if action=='drop':self.load(data)
    elif action in ('loaded','load_error'):self.dataset_event(action,data)
    elif action=='calculation_rows':
     task_id,rows,done,total,workers=data
     if task_id==self.backtest_generation and self.backtest_active() and not self.backtest_cancel_event.is_set():
      latest_rows=(rows,done,total,workers)
    elif action=='backtest_progress':
     task_id,message=data
     if task_id==self.backtest_generation and self.backtest_active():
      if self.backtest_cancel_event.is_set() or self.backtest_pause_event.is_set():continue
      if message.startswith('准备回测｜'):
       self.performance_board.info.set(message)
       self.status.set(message)
       continue
      import re
      m=re.search(r'(\d+)\s*/\s*(\d+)',str(message))
      if m and int(m.group(2))>0:
       pct=100.0*int(m.group(1))/int(m.group(2))
       self.set_progress('determinate',message,pct)
      else:
       self.status.set(message)
    elif action=='backtested_multi':
     task_id,summary,out,trades,report,daily_counts=data
     if task_id!=self.backtest_generation or not self.backtest_active():continue
     latest_rows=None
     if self.backtest_cancel_event.is_set():
      discard_partial_report(out)
      self.finish_backtest(cancelled=True);continue
     if self.backtest_pause_event.is_set():
      self.events.put((action,data));break
     try:
      out=out.replace(out.with_name(out.name.removeprefix('.partial_')))
     except OSError as error:
      discard_partial_report(out)
      self.finish_backtest(error=str(error));continue
     self.finish_backtest()
     grouped={}
     for trade in trades:grouped.setdefault(trade['strategy'],[]).append(trade)
     self.cache={s['strategy']:dict(summary=s,trades=grouped.get(s['strategy'],[]),output=out,report=report,_daily_counts=daily_counts) for s in summary}
     self.clear_view_indexes()
     self.summary_period.set('全部')
     if self.strategy.get() not in self.cache:self.strategy.set(next(iter(self.cache)))
     final_rows=[dict(row,done_rounds=row['eligible_complete_rounds']+row['excluded_incomplete_rounds'],total_rounds=row['eligible_complete_rounds']+row['excluded_incomplete_rounds']) for row in summary]
     total=final_rows[0]['total_rounds'] if final_rows else 0
     self.update_calculation_view(final_rows,total,total,getattr(self,'_calculation_workers',1));latest_rows=None
     self.show_result();self.notebook.select(self.summary_tab);self.set_progress('done','✓ 回测完成，结果已显示在软件内。')
     halted=[s for s in summary if s.get('risk_status')=='回撤熔断']
     if halted:
      from quant_ui import dialogs as messagebox
      messagebox.post('warning','回撤熔断警告','以下策略的峰值累计回撤已达到或超过 30U 硬熔断线，触发后已停止后续开仓：\n\n'+'\n'.join('%s：%s 峰值回撤 %.4f USDT，%s'%(s['strategy'],s.get('liquidation_day') or '日期未知',s.get('liquidation_loss') or 0,s.get('liquidation_time') or '时间未知') for s in halted))
    elif action in ('backtest_cancelled','backtest_error'):
     task_id,error=(data,None) if action=='backtest_cancelled' else data
     if task_id==self.backtest_generation and self.backtest_active():
      latest_rows=None
      self.finish_backtest(error=error,cancelled=error is None)
    elif action=='export_done':
     from quant_ui import dialogs as messagebox
     self.exporting=False;self.update_run_controls()
     self.status.set('回测数据已导出：'+data);messagebox.post('info','导出完成','回测数据已保存到：\n'+data)
    elif action=='export_error':
     from quant_ui import dialogs as messagebox
     self.exporting=False;self.update_run_controls()
     self.status.set('导出失败：'+data);messagebox.post('error','导出失败',data)
  except queue.Empty:pass
  finally:
   self.root.after(100,self.poll)
  if latest_rows is not None and self.backtest_active() and not self.backtest_cancel_event.is_set():
   self._calculation_workers=latest_rows[3];self.update_calculation_view(*latest_rows)


def gui():
 import tkinter as tk
 root=tk.Tk();DesktopApp(root);root.mainloop()

if __name__=='__main__':
 multiprocessing.freeze_support()
 main()
