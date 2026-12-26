# -*- coding: utf-8 -*-
"""C1.0_C段_极值深V反杀：高波深过冲（≥0.80σ）+ 15s 动量确认反穿目标价，压力化 Merton 定价（C段稳健核心）。仅在C段北京时间 21:30-02:30 开仓；持有到期结算。"""
import math
import statistics

ENABLED = True
STRATEGY = {
    "name": 'C1.0_C段_极值深V反杀', "series": 'C', "version": '1.0', "category": 'C段',
    "mode": "momentum", "stake": 3.0, "min_stake": 1.8, "max_stake": 4.5, "daily_safety_buffer": 0.5,
    "entry_start": 125, "entry_end": 250, "lookback": 15, "trend_lookback": 160, "continuous_lookback_seconds": 160,
    "history_lookback_seconds": 600, "min_clean_rounds": 0, "min_speed": 0.0, "min_impulse": 0.0, "min_distance": 0.0,
    "min_entry_ask": 0.15, "max_entry_ask": 0.90, "max_spread": 0.035, "tp": None, "stop_loss": None, "exit_remaining": 0,
    "flip_multiple": 0.0, "flip_min_impulse": 9999.0, "allow_reentry": False,
}

S2=math.sqrt(2.0);HP=math.pi/2.0;NINV=statistics.NormalDist().inv_cdf
def _f(x):
 if isinstance(x,bool):return None
 try:x=float(x);return x if math.isfinite(x) else None
 except Exception:return None
def _phi(z):return 0.5*(1.0+math.erf(z/S2))
def _t5(z):
 t=z*math.sqrt(5.0/3.0);c=5.0+t*t
 return 0.5+(t/(math.pi*math.sqrt(c)))*(1.0+10.0/(3.0*c))+math.atan(t/math.sqrt(5.0))/math.pi
def _seg(c):
 st=_f((c.get('round') or {}).get('start'))
 if st is None:return None
 m=int((((st/1000.0 if st>1e11 else st)+28800.0)%86400.0)//60)
 return 'A' if 150<=m<690 else ('B' if 690<=m<1290 else 'C')
def _ok(c):
 f=_f(c.get('fee_rate_bps'))
 return not c.get('position') and bool((c.get('data_quality') or {}).get('ready',False)) and (f is None or 0<=f<=250)
def _fsp(c):
 st=(c.get('state') or {}).get('round');ek=int((_f(c.get('elapsed')) or 0)//3)
 if isinstance(st,dict) and st.get('_fk')==ek:return st.get('_fv')
 pv,sp=c.get('price'),c.get('spot')
 try:v=_f(pv.fair_spot(sp,60,15,2000)) if pv and sp else None
 except Exception:v=None
 if isinstance(st,dict):st['_fk']=ek;st['_fv']=v
 return v
def _be(c,a):
 fees=c.get('fees');b=_f(fees.break_even_probability(a)) if fees else None
 return max(b,a) if b is not None else a
def _q(c,s,lo,hi,spm=0.025,mu=2.8):
 a,b,q=_f(c.get(s+'_ask')),_f(c.get(s+'_bid')),_f(c.get(s+'_ask_size'))
 return (a,b,q) if None not in (a,b,q) and q>0 and 0<b<a<1 and lo<=a<=hi and a-b<=spm+1e-9 and a*q>=mu else None
def _micro(c,s):
 a,b,qa,qb=_f(c.get(s+'_ask')),_f(c.get(s+'_bid')),_f(c.get(s+'_ask_size')),_f(c.get(s+'_bid_size'))
 if None in (a,b,qa,qb) or qa+qb<=0 or not 0<b<a<1:return None,None
 mid=0.5*(a+b);imb=(qb-qa)/(qb+qa)
 return mid+(a-b)*imb*(1.0+0.5*imb*imb)/3.0,mid
def _br(c,s):
 qa,qb=_f(c.get(s+'_ask_size')),_f(c.get(s+'_bid_size'))
 return qb/(qa+qb) if qa is not None and qb is not None and qa+qb>0 else None
def _bns(c,pv,w=180,tag='p'):
 st=(c.get('state') or {}).get('round');ek=(tag,w,int((_f(c.get('elapsed')) or 0)//5))
 if isinstance(st,dict) and st.get('_bk')==ek:return st.get('_bv')
 pts=pv.points(w) if pv else None
 if not pts or len(pts)<16:return None
 sm,lt=[],None
 for ts,px in pts:
  tf,pf=_f(ts),_f(px)
  if tf is not None and pf is not None and (lt is None or tf-lt>=2850):sm.append((tf,pf));lt=tf
 rs,ds=[],[]
 for (t0,p0),(t1,p1) in zip(sm,sm[1:]):
  d=(t1-t0)/1000.0
  if 0.5<=d<=10.0:rs.append((p1-p0)/math.sqrt(d));ds.append(d)
 m=len(rs)
 if m<8:v=None
 else:
  rv=sum(r*r for r in rs)/m;bv=HP*sum(abs(a)*abs(b) for a,b in zip(rs,rs[1:]))/(m-1)
  cv=min(rv,bv);jv=max(0.0,rv-bv);sb=math.sqrt(max(0.04,cv));sr=math.sqrt(max(0.04,rv))
  js=[r*r for r in rs if abs(r)>2.5*sb];tot=sum(ds)
  v=dict(rv=rv,cv=cv,jv=jv,sb=sb,sr=sr,lam=len(js)/max(30.0,tot),dsq=(jv*tot/len(js)) if js else 12.0*cv,rs=rs)
 if isinstance(st,dict):st['_bk']=ek;st['_bv']=v
 return v
def _mert(d,tau,cv,lam,dsq):
 lt=max(0.0,min(8.0,lam*tau));po=math.exp(-lt);ps=ws=0.0
 for n in range(5):
  if n>0:po*=lt/n
  ps+=po*_phi(d/math.sqrt(max(1e-6,cv*tau+n*dsq)));ws+=po
 return ps/max(1e-9,ws)
def _kelly(c,s,a,pw,lo_s=1.5,hi_s=3.5,mul=10.5,pa=0.72,pk=0.20):
 be=_be(c,a);ed=pw-be
 if ed<=0:return None
 fs=ed/max(0.18,1.0-be);sk=max(0.45,1.0-pk*max(0.0,a-pa)/0.14)
 raw=min(hi_s,max(lo_s,mul*fs*sk));ac=c.get('account') or {}
 lim=[raw,hi_s]+[_f(ac.get(k)) for k in ('available_cash','max_order_usdt') if _f(ac.get(k)) is not None]
 rr=_f(ac.get('daily_remaining_risk'))
 if rr is not None:lim.append(max(0.0,rr-0.5))
 sz=_f(c.get(s+'_ask_size'))
 if not sz or sz<=0:return None
 lim.append(sz*a/1.25);amt=math.floor(min(lim)*100+1e-9)/100.0
 return amt if amt>=lo_s else None
def _cr(pv,ref,tgt,lb=60):
 vs=[ref]+[_f(pv.at(k,4)) for k in range(5,lb+1,5)]
 if any(v is None for v in vs):return 99
 sg=[1 if v>tgt else -1 for v in vs if v!=tgt]
 return sum(a!=b for a,b in zip(sg,sg[1:]))

def c1(c):
 if _seg(c)!='C' or not _ok(c):return None
 el,rem,ref,tgt=_f(c.get('elapsed')),_f(c.get('remaining')),_f(c.get('reference')),_f(c.get('target'))
 if None in (el,rem,ref,tgt) or not 125<=el<=250 or ref==tgt:return None
 s='up' if ref>tgt else 'down';g=1.0 if s=='up' else -1.0;q=_q(c,s,0.48,0.68,0.03,2.4)
 if not q:return None
 pv,sp,fsp=c.get('price'),c.get('spot'),_fsp(c);b=_bns(c,pv,150) if pv else None
 if None in (pv,sp,fsp,b) or (ref-tgt)*(fsp-tgt)<=0:return None
 sp3,sp15=_f(sp.change(3)),_f(sp.change(15))
 if None in (sp3,sp15) or sp15*g<0.45*b['sr']*3.873 or not (-0.3*b['sr']<=sp3*g<=1.9*b['sr']*1.732):return None
 ps=[v for v in (_f(pv.at(k,4)) for k in range(20,int(min(155,el)),6)) if v is not None]
 if len(ps)<8:return None
 ex=((tgt-min(ps)) if g>0 else (max(ps)-tgt))/(b['sr']*math.sqrt(60.0))
 if ex<0.80:return None
 dc=min(abs(ref-tgt),abs(fsp-tgt));pm=_mert(dc,rem,b['rv'],max(0.012,b['lam']),max(b['dsq'],10.0*b['cv']))
 am=_kelly(c,s,q[0],pm,1.8,4.5,13.5) if pm-_be(c,q[0])>=0.04 and pm-q[0]>=0.05 else None
 return {'side':s,'amount':am,'hold_to_settlement':True,'reason':'c1'} if am else None


def decide(context):
    try:
        return c1(context)
    except Exception:
        return None
