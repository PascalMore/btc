"""Presentation only. No account, market or order access."""
import tkinter as tk
from tkinter import ttk
from math import sin, cos, pi

BG = '#040e1b'
NAV = '#071324'
CARD = '#091828'
FIELD = '#0d2035'
LINE = '#2b4a68'
TEXT = '#f1f6ff'
SOFT = '#bed0e5'
MUTED = '#96aec9'
CYAN = '#0ae8f3'
UP = '#41efbf'
DOWN = '#ff7188'
BLUE = '#237aff'
AMBER = '#ffbf45'


def font(px=15, bold=False, family='Microsoft YaHei UI'):
    return (family, -px, 'bold' if bold else 'normal')


def theme(root):
    dialogs.root=root
    dark_window(root)
    s = ttk.Style(root)
    s.theme_use('clam')
    root.option_add('*TCombobox*Listbox.background', FIELD)
    root.option_add('*TCombobox*Listbox.foreground', TEXT)
    root.option_add('*TCombobox*Listbox.selectBackground', '#155593')
    root.option_add('*TCombobox*Listbox.selectForeground', 'white')
    root.option_add('*TCombobox*Listbox.font', font(14))
    s.configure('.', font=font(14), background=CARD, foreground=TEXT,
                darkcolor=LINE, lightcolor=LINE, bordercolor=LINE, troughcolor=BG,
                fieldbackground=FIELD, selectbackground='#17487a', selectforeground=TEXT)
    s.configure('TFrame', background=CARD)
    s.configure('TLabel', background=CARD, foreground=TEXT)
    s.configure('Muted.TLabel', foreground=SOFT, font=font(14))
    s.configure('TEntry', insertcolor=CYAN, padding=5)
    for kind, color, edge, hot, fg in [
        ('', FIELD, '#53708e', '#183451', TEXT),
        ('Accent.', '#186eff', BLUE, '#3188ff', 'white'),
        ('End.', '#df3857', '#ff5574', '#ef415c', 'white'),
        ('Danger.', '#180f20', '#ff334e', '#401b2a', '#ff5166'),
        ('Quiet.', CARD, CARD, FIELD, SOFT)]:
        name = kind + 'TButton'
        s.configure(name, padding=(12, 7), font=font(15, True), relief='raised',
                    background=color, foreground=fg, borderwidth=1,
                    lightcolor=color, darkcolor=color, bordercolor=edge, focusthickness=0)
        s.map(name, background=[('disabled','#112339'), ('pressed','#164578'), ('active',hot)],
              foreground=[('disabled','#8095ad'), ('active',fg)],
              bordercolor=[('disabled',LINE),('focus',CYAN),('active',CYAN if not kind=='Danger.' else DOWN)],
              lightcolor=[('disabled','#112339'),('active',hot)],
              darkcolor=[('disabled','#112339'),('active',hot)])
    s.configure('Compact.TButton', font=font(14), padding=(8,4))
    s.configure('TCombobox', padding=(7,5), font=font(14), background=FIELD, foreground=TEXT,
                lightcolor=FIELD, darkcolor=FIELD, bordercolor='#476787', arrowcolor=SOFT, arrowsize=13)
    s.configure('Compact.TCombobox', padding=(4,3))
    s.map('TCombobox', fieldbackground=[('readonly',FIELD)], foreground=[('disabled',MUTED),('readonly',TEXT)],
          selectbackground=[('readonly',FIELD)], selectforeground=[('readonly',TEXT)],
          background=[('active','#183451'),('readonly',FIELD)], bordercolor=[('focus',CYAN)])
    for name in ('TCheckbutton','TRadiobutton'):
        s.configure(name, background=CARD, foreground=TEXT, indicatorbackground=FIELD)
        s.map(name, background=[('active',FIELD)], indicatorbackground=[('selected',BLUE)])
    s.configure('Treeview', rowheight=32, borderwidth=0, background=CARD, fieldbackground=CARD,
                foreground=TEXT, font=font(14))
    s.configure('Treeview.Heading', background='#0c1e31', relief='flat', foreground=TEXT,
                padding=(3,9), font=font(14,True), borderwidth=0)
    s.map('Treeview.Heading',background=[('active','#18406a')])
    s.map('Treeview',background=[('selected','#113968')], foreground=[('selected','#ffffff')])
    for orient in ('Horizontal','Vertical'):
        s.configure(orient+'.TScrollbar',background=LINE,troughcolor=CARD,arrowcolor=SOFT,
                    darkcolor=LINE,lightcolor=LINE,bordercolor=CARD,arrowsize=11)
        s.map(orient+'.TScrollbar',background=[('active','#40678e')])
    s.configure('TPanedwindow',background=BG)
    s.configure('Sash',sashthickness=9,gripcount=0)
    s.configure('Main.TNotebook', background=BG, tabmargins=(0,0,0,0),borderwidth=1)
    s.configure('Main.TNotebook.Tab', background=CARD,foreground=SOFT,font=font(16,True),
                padding=(21,9),bordercolor=LINE,lightcolor=LINE,darkcolor=LINE)
    s.map('Main.TNotebook.Tab',padding=[('selected',(21,9))],expand=[('selected',(0,0,0,0))],foreground=[('selected',CYAN),('active',TEXT)],
          background=[('selected','#083447'),('active',FIELD)],
          bordercolor=[('selected',CYAN)],lightcolor=[('selected',CYAN)])
    for name, color in [('Accent',CYAN),('Live',UP),('Real',CYAN)]:
        s.configure(name+'.Horizontal.TProgressbar',troughcolor='#172c42',background=color,
                    bordercolor=LINE,lightcolor=color,darkcolor=color,thickness=10)


def rounded(c, x, y, w, h, r, fill, outline, width=1):
    c.create_polygon(x+r,y,x+w-r,y,x+w,y,x+w,y+r,x+w,y+h-r,x+w,y+h,x+w-r,y+h,
                     x+r,y+h,x,y+h,x,y+h-r,x,y+r,x,y,smooth=True,splinesteps=20,
                     fill=fill,outline=outline,width=width)


def card(parent, pad=14, vertical=10):
    outer = tk.Canvas(parent, highlightthickness=0, bd=0, bg=BG, width=1, height=1)
    inner = tk.Frame(outer, bg=CARD)
    inner.place(x=pad,y=vertical,relwidth=1,relheight=1,width=-2*pad,height=-2*vertical)
    def resize(e):
        outer.delete('all')
        rounded(outer,1,1,e.width-2,e.height-2,10,CARD,LINE)
    outer.bind('<Configure>',resize)
    return outer, inner


def bar(parent, height, **kw):
    host, inner = card(parent, **kw)
    host.configure(height=height)
    host.pack(fill='x',pady=(0,11))
    return inner


def label(parent, text='', size=15, color=TEXT, bold=False, var=None, **kw):
    return tk.Label(parent, text=text, textvariable=var, fg=color, bg=parent['bg'],
                    font=font(size,bold), bd=0, padx=0,pady=0, **kw)


def button(parent, text, cmd, style='', side='left', gap=5, **kw):
    kw.setdefault('width',-1)
    b=ttk.Button(parent,text=text,command=cmd,style=style+'TButton',cursor='hand2',**kw)
    b.pack(side=side,padx=gap)
    return b


def menu(parent):
    return tk.Menu(parent,tearoff=False,bg=FIELD,fg=TEXT,activebackground='#124679',
                   activeforeground=TEXT,font=font(15),bd=0)


def popup(widget, m):
    m.tk_popup(widget.winfo_rootx(),widget.winfo_rooty()+widget.winfo_height())


def refresh_button(parent, action, tip='重新读取策略文件', side='right', padx=(3, 6)):
    c=tk.Canvas(parent,width=35,height=35,bg=CARD,bd=0,highlightthickness=0,cursor='hand2',takefocus=True)
    c.pack(side=side,padx=padx)
    c.create_arc(7,7,28,28,start=49,extent=292,style='arc',width=2,outline=CYAN)
    c.create_polygon(26,5,26,14,17,14,fill=CYAN)
    hint=tk.Label(parent,text=tip,font=font(13),bg=FIELD,fg=TEXT,padx=9,pady=4)
    def hover(active):
        c.configure(bg=FIELD if active else CARD)
        if active:
            if side=='left':
                hint.place(in_=c,x=40,rely=.5,anchor='w')
            else:
                hint.place(in_=c,x=-5,rely=.5,anchor='e')
            hint.lift()
        else:hint.place_forget()
    for seq in ('<Enter>','<FocusIn>'):c.bind(seq,lambda e:hover(True))
    for seq in ('<Leave>','<FocusOut>'):c.bind(seq,lambda e:hover(False))
    for seq in ('<ButtonRelease-1>','<Return>','<space>'):c.bind(seq,lambda e:(hover(False),action()))
    return c


def nav(app):
    root=app.root
    head=tk.Frame(root,bg=NAV,height=62,padx=24)
    head.pack(fill='x')
    head.pack_propagate(False)
    logo=tk.Canvas(head,width=48,height=36,bg=NAV,highlightthickness=0)
    logo.pack(side='left',padx=(2,10))
    for i in range(3):
        x,y=i*12,23-i*9
        logo.create_polygon(x,31,x+10,31,x+10+(31-y)*.4,y,x+(31-y)*.4,y,fill=CYAN)
    label(head,'BTC 5M QUANT',23,TEXT,True).pack(side='left')
    tk.Frame(head,bg=LINE,width=1,height=26).pack(side='left',padx=(25,12))
    app.nav_items={}
    for mode,text in [('history','历史模拟盘'),('live','实时模拟盘'),('real','真实交易盘')]:
        box=tk.Frame(head,bg=NAV)
        box.pack(side='left',fill='y',padx=6)
        line=tk.Frame(box,bg=NAV,height=4)
        line.pack(side='bottom',fill='x')
        b=tk.Button(box,text=text,command=lambda k=mode:app.show_mode(k),bg=NAV,fg=SOFT,
                    activebackground=NAV,activeforeground=CYAN,font=font(18,True),bd=0,
                    relief='flat',highlightthickness=0,padx=21,cursor='hand2')
        b.pack(fill='both',expand=True)
        app.nav_items[mode]=(b,line)
    settings=menu(head)
    settings.add_command(label='文件选择…',command=app.open_file_picker)
    settings.add_command(label='使用说明',command=app.help)
    gear=tk.Button(head,text='⚙',font=('Segoe UI Symbol',-24),bg=NAV,fg=SOFT,
                   activebackground=NAV,activeforeground=CYAN,relief='flat',bd=0,cursor='hand2',
                   command=lambda:popup(gear,settings))
    gear.pack(side='right')
    tk.Frame(head,bg=LINE,width=1,height=24).pack(side='right',padx=16)
    app.lock_status=label(head,'实盘已锁定',16)
    app.lock_status.pack(side='right')
    shield=tk.Canvas(head,width=31,height=30,bg=NAV,highlightthickness=0)
    shield.pack(side='right',padx=6)
    shield.create_line(15,3,25,7,24,18,21,23,15,27,9,23,6,18,5,7,15,3,fill=CYAN,width=2)
    shield.create_line(10,14,14,18,20,11,fill=CYAN,width=2)
    tk.Frame(root,bg=LINE,height=1).pack(fill='x')
    def size_nav(e):
        if e.widget is root:
            height=48 if e.height<790 else 62
            if int(head['height'])!=height:head.configure(height=height)
    root.bind('<Configure>',size_nav,add='+')
    app.mode_content=tk.Frame(root,bg=BG)
    app.mode_content.pack(fill='both',expand=True)
    for kind in app.nav_items:
        setattr(app,kind+'_host',tk.Frame(app.mode_content,bg=BG,padx=18,pady=12))


def heading(parent, title, var):
    box=tk.Frame(parent,bg=BG,height=51)
    box.pack(fill='x',pady=(0,7))
    box.pack_propagate(False)
    title_label=label(box,title,30,TEXT,True)
    title_label.pack(side='left',padx=6)
    def compact(e):
        small=e.height<700
        if int(box['height'])!=(35 if small else 51):
            box.configure(height=35 if small else 51)
            title_label.configure(font=font(23 if small else 30,True))
    parent.bind('<Configure>',compact,add='+')
    status=label(box,size=16,bold=True)
    status.pack(side='right',padx=7)
    def refresh(*_):
        text=var.get().split('｜')[0]
        color=DOWN if any(k in text for k in ('失败','异常','锁停','错误','禁止')) else (
            UP if any(k in text for k in ('完成','运行中','成功','已验证')) else AMBER)
        status.configure(text='●  '+text,fg=color)
    var.trace_add('write',refresh)
    refresh()


def metric_strip(parent):
    host=tk.Frame(parent,bg=LINE,padx=1,pady=1)
    host.pack(fill='x',pady=(0,11))
    row=tk.Frame(host,bg=FIELD,pady=9)
    row.pack(fill='x')
    fields=[]
    for i,(icon,name) in enumerate([('↗','净收益'),('◎','胜率'),('▣','有效平仓'),('↑','盈利'),('↘','亏损')]):
        row.columnconfigure(i,weight=3 if not i else 2,uniform='stat')
        col=tk.Frame(row,bg=FIELD,padx=20)
        col.grid(row=0,column=i,sticky='ew')
        if i:tk.Frame(row,bg='#44607c',width=1).grid(row=0,column=i,sticky='nsw',pady=8)
        label(col,icon+'   '+name,15,SOFT).pack(anchor='w')
        v=label(col,'—',24,[UP,'#67eadf',TEXT,UP,DOWN][i],True)
        v.pack(anchor='w')
        fields.append(v)
    def show(r):
        r=r or {}
        pnl,rate=r.get('known_net_profit'),r.get('win_rate')
        fields[0].configure(fg=DOWN if pnl is not None and pnl<0 else UP)
        for w,value in zip(fields,[
                '%+.4f  USDT'%pnl if pnl is not None else '—',
                '%.1f%%'%(100*rate) if rate is not None else '—',
                r.get('closed_rounds','—'),r.get('winning_rounds','—'),r.get('losing_rounds','—')]):
            w.configure(text=value)
    return show

def warmup(panel, kind):
    row=bar(panel.parent,45,vertical=6)
    panel.warmup_var=tk.StringVar(value='等待开始  ·  启动后自动预热 180 秒（3 分钟）')
    panel.warmup_pct=tk.StringVar(value='0%')
    label(row,var=panel.warmup_pct,color=SOFT,width=5).pack(side='right')
    panel.warmup_bar=ttk.Progressbar(row,style=kind+'.Horizontal.TProgressbar',length=295,maximum=100)
    panel.warmup_bar.pack(side='right',padx=10)
    panel.warmup_label=label(row,var=panel.warmup_var,color=SOFT,width=1,anchor='w',bold=True)
    panel.warmup_label.pack(side='left',fill='x',expand=True)


def event_list(parent):
    host=tk.Frame(parent,bg=CARD)
    host.pack(fill='both',expand=True)
    log=tk.Listbox(host,bg=CARD,fg=TEXT,selectbackground='#153963',bd=0,highlightthickness=0,
                   activestyle='none',font=font(15),width=1,height=1)
    scroll=ttk.Scrollbar(host,orient='horizontal',command=log.xview)
    def show_scroll(start,end):
        if float(start)==0 and float(end)==1:scroll.pack_forget()
        elif not scroll.winfo_manager():scroll.pack(side='bottom',fill='x',before=log)
        scroll.set(start,end)
    log.pack(fill='both',expand=True)
    log.configure(xscrollcommand=show_scroll)
    return log


def dial(panel):
    c=panel.dial
    w,h=c.winfo_width(),c.winfo_height()
    if w<10 or h<10:return
    c.delete('all')
    text=panel.round_time.get()
    parts=text.split(':')
    remaining=int(parts[0])*60+int(parts[1]) if len(parts)==2 else 0
    x,y=w*.245,h*.48
    r=min(w*.208,h*.43)
    for i in range(60):
        angle=i*pi/30
        c.create_line(*[v for radius in (r*.84,r) for v in
                        (x+sin(angle)*radius,y-cos(angle)*radius)],
                      fill=CYAN if i*5<remaining else '#124156',width=max(2,r*.072))
    c.create_text(x,y,text=text if remaining or ':' in text else '--:--',
                  font=font(int(r*.44),True,'Segoe UI'),fill=CYAN)
    c.create_line(w*.49,y-r,w*.49,y+r,fill=LINE)
    for j,(title,line) in enumerate(zip(('目标价','参考价','价差'),panel.round_detail.get().splitlines())):
        yy=y+(j-1.5)*r*.43
        size=max(12,min(21,int(w*.039)))
        c.create_text(w*.54,yy,text=title,anchor='w',font=font(size),fill=SOFT)
        c.create_text(w*.98,yy,text=line.split()[-1],anchor='e',font=font(size+2,True,'Segoe UI'),fill=TEXT)
    c.create_line(w*.54,y+r*.51,w*.98,y+r*.51,fill=LINE)
    c.create_text(w*.76,y+r*.83,text=panel.connection.get(),font=font(max(11,min(15,int(w*.031)))),fill=SOFT)


def live(panel):
    controls=bar(panel.parent,62,vertical=7)
    label(controls,'◇   策略',16,SOFT).pack(side='left',padx=(4,15))
    panel.strategy_controls=tk.Frame(controls,bg=CARD)
    panel.strategy_controls.pack(side='left')
    panel.end_btn=button(controls,'×   结束本次',panel.end_session,'End.','right')
    panel.reset_risk_btn=button(controls,'↻   重置风控状态',panel.reset_daily_risk,'','right')
    panel.stop_btn=button(controls,'□   停止',panel.stop,'Accent.','right',state='disabled')
    panel.start_btn=button(controls,'▶   开始实时模拟',panel.start,'Accent.','right')
    warmup(panel,'Live')
    body=tk.Frame(panel.parent,bg=BG)
    body.pack(fill='both',expand=True)
    for i,n in enumerate((28,28,7,37)):body.columnconfigure(i,weight=n,uniform='live')
    for i,n in enumerate((59,41)):body.rowconfigure(i,weight=n,uniform='body')
    def tile(i,j,span=1):
        out,inside=card(body)
        out.grid(row=i,column=j,columnspan=span,padx=(0,0 if j+span==4 else 12),
                 pady=(0,11 if i==0 else 0),sticky='nsew')
        return inside
    chart=tile(0,0,3)
    top=tk.Frame(chart,bg=CARD)
    top.pack(fill='x',pady=4)
    label(top,'╫   BTC 实时价格  ·  最近 180 秒',17,TEXT,True).pack(side='left')
    label(top,var=panel.price_text,color=CYAN,size=15).pack(side='right')
    panel.chart=tk.Canvas(chart,bg='#061524',highlightthickness=1,highlightbackground=LINE)
    panel.chart.pack(fill='both',expand=True,pady=(8,4))
    panel.chart.bind('<Configure>',lambda e:panel.draw_chart(force=True))
    current=tile(0,3)
    label(current,'◷   当前五分钟',18,TEXT,True).pack(anchor='w',pady=4)
    panel.dial=tk.Canvas(current,bg=CARD,highlightthickness=0)
    panel.dial.pack(fill='both',expand=True)
    panel.dial.bind('<Configure>',lambda e:dial(panel))
    def redraw(*_):
        state=(panel.round_time.get(),panel.round_detail.get(),panel.connection.get())
        if state!=getattr(panel,'_last_dial',None):
            panel._last_dial=state
            if panel.dial.winfo_ismapped():dial(panel)
    panel.dial.bind('<Map>',lambda e:dial(panel))
    for var in (panel.round_time,panel.round_detail,panel.connection):
        var.trace_add('write',redraw)
    for i,(title,color,variables) in enumerate([('↗   涨 UP',UP,panel.up_vars),('↘   跌 DOWN',DOWN,panel.down_vars)]):
        q=tile(1,i)
        q.columnconfigure(0,weight=1)
        for n,weight in enumerate((2,4,2,0,2)):q.rowconfigure(n,weight=weight)
        label(q,title,19,color,True).grid(row=0,column=0,sticky='w')
        label(q,var=variables[0],size=42,color=color,bold=True).grid(row=1,column=0,sticky='w')
        label(q,var=variables[1],size=17).grid(row=2,column=0,sticky='w')
        tk.Frame(q,bg=LINE,height=1).grid(row=3,column=0,sticky='ew')
        depth=label(q,var=variables[2],size=13,color=SOFT)
        depth.grid(row=4,column=0,sticky='w')
        q.bind('<Configure>',lambda e,v=depth:v.configure(font=font(11 if e.width<300 else 13)))
    events=tile(1,2,2)
    tabs=tk.Frame(events,bg=CARD)
    tabs.pack(fill='x')
    panel.log=event_list(events)
    acct=label(events,var=panel.account_text,anchor='nw',justify='left',color=SOFT,wraplength=400)
    def switch(view):
        for child in (panel.log.master,acct):child.pack_forget()
        (panel.log.master,acct)[view].pack(fill='both',expand=True,pady=5)
        for j,b in enumerate(tabs.winfo_children()):
            b.configure(fg=CYAN if j==view else SOFT)
    for j,name in enumerate(('▤   运行日志','模拟账户')):
        b=label(tabs,name,16,TEXT,True,cursor='hand2')
        b.pack(side='left',padx=(0,22),pady=5)
        b.bind('<Button-1>',lambda e,index=j:switch(index))
    tk.Frame(events,bg=LINE,height=1).pack(fill='x')
    switch(0)


def lock_art(c, message):
    w,h=c.winfo_width(),c.winfo_height()
    c.delete('all')
    s=min(w/570,h/355,1.22)
    if s<.15:return
    def xy(a,b):return (w/2+a*s,h/2+b*s)
    def line(points,color,width=1):
        c.create_line(*[v for point in points for v in xy(*point)],fill=color,width=width*s,joinstyle='round')
    for k in range(-4,5):
        for sign in (1,-1):
            line([(-180+sign*k*23,sign*65+k*11),(180+sign*k*23,-sign*65+k*11)],'#0a233c')
    for y in (39,14):
        points=[(-124,y),(0,y-47),(124,y),(0,y+47),(-124,y)]
        c.create_polygon(*[v for point in points for v in xy(*point)],fill='#092444' if y>30 else '#103c67')
        for col,width in [('#082b53',8),('#1360ac',3),('#72dcff',1)]:
            line(points,col,width)
    for col,thick in [('#072a57',21),('#0358ad',15),('#58e2ff',11),('#068cf5',8),('#093674',5)]:
        c.create_arc(*xy(-30,-94),*xy(30,-28),start=0,extent=180,style='arc',outline=col,width=thick*s)
        for dx in (-30,30):line([(dx,-62),(dx,-35)],col,thick)
    for offset,col in [(6,'#08396e'),(3,'#0577db'),(0,'#72eaff')]:
        rounded(c,*xy(-43-offset,-42-offset),(86+offset*2)*s,(74+2*offset)*s,8*s,'#07498f',col,2*s)
    line([(-39,-33),(-39,24)],'#067dda',3)
    c.create_oval(*xy(-8,-18),*xy(8,-2),fill=NAV,outline=CYAN,width=2*s)
    line([(0,-6),(0,12)],CYAN,10)
    line([(0,-7),(0,11)],NAV,7)
    c.create_text(*xy(0,115),text='暂无事件记录',fill=TEXT,font=font(max(15,int(23*s)),True))
    c.create_text(*xy(0,148),text=message,fill=SOFT,font=font(max(12,int(17*s))))


def real(p):
    top=bar(p.parent,72)
    p.strategy_box=ttk.Combobox(top,textvariable=p.strategy_var,state='readonly',width=10,height=10,font=font(15))
    p.strategy_box.pack(side='left',padx=(0,8),fill='x',expand=True)
    for text,cmd in [('凭据设置',p.credentials_dialog),('验证账户',p.test_connection),
                     ('检查授权',p.check_approvals),('执行授权',p.execute_approvals)]:
        button(top,text,cmd,gap=4)
    tk.Frame(top,bg=LINE,width=1,height=32).pack(side='left',padx=12)
    p.kill_btn=button(top,'⚠   紧急撤单',p.emergency_stop,'Danger.',gap=4)
    p.stop_btn=button(top,'□   安全停止',p.stop,gap=4,state='disabled')
    p.start_btn=button(top,'开始真实交易',p.start,'Accent.',gap=4,state='disabled')
    warmup(p,'Real')
    body=tk.Frame(p.parent,bg=BG)
    body.pack(fill='both',expand=True)
    body.columnconfigure(0,weight=42,uniform='real')
    body.columnconfigure(1,weight=58,uniform='real')
    body.rowconfigure(0,weight=1)
    left,account=card(body,23,14)
    left.grid(row=0,column=0,sticky='nsew',padx=(0,14))
    right,events=card(body,18,14)
    right.grid(row=0,column=1,sticky='nsew')
    def divider(host):
        tk.Frame(host,bg=LINE,height=1).pack(fill='x',pady=8)
    label(account,'◇   账户与硬风控',20,TEXT,True).pack(anchor='w')
    divider(account)
    label(account,'▏ 今日已实现盈亏',16,CYAN,True).pack(anchor='w')
    pnl=label(account,'—',31,UP,True)
    pnl.pack(anchor='w',pady=(0,4))
    limits=tk.Frame(account,bg=CARD)
    limits.pack(fill='both',expand=True)
    limits.columnconfigure(1,weight=1)
    for j,(title,value) in enumerate((
            ('单笔上限','%.2f  U'%p.config['max_order_usdt']),
            ('单局累计上限','%.2f  U'%p.config['max_round_usdt']),
            ('连亏影子熔断','%d 笔 / 虚拟赢 %d 局'%(p.config['consecutive_loss_limit'],p.config['shadow_recovery_wins'])),
            ('峰值回撤停盘','%.2f  U'%p.config['max_peak_drawdown_usdt']),
            ('最大滑点','%.2f%%'%(p.config['slippage_bps']/100)))):
        limits.rowconfigure(j,weight=1)
        label(limits,title,16,SOFT).grid(row=j,column=0,sticky='w')
        label(limits,value,17).grid(row=j,column=1,sticky='e')
    divider(account)
    label(account,'▣   凭据状态',17,TEXT,True).pack(anchor='w')
    creds=tk.Frame(account,bg=CARD)
    creds.pack(fill='both',expand=True)
    creds.columnconfigure(1,weight=1)
    p.credential_fields=[]
    for j,title in enumerate(('Predict 账户','API Key','Privy 私钥')):
        creds.rowconfigure(j,weight=1)
        label(creds,title,15,SOFT).grid(row=j,column=0,sticky='w')
        v=label(creds,'—',15)
        v.grid(row=j,column=1,sticky='e')
        p.credential_fields.append(v)
    divider(account)
    label(account,var=p.account_text,size=14,color=SOFT,justify='left').pack(anchor='w')
    p.pnl_label=pnl
    head=tk.Frame(events,bg=CARD)
    head.pack(fill='x')
    label(head,'▤   实盘事件记录',20,TEXT,True).pack(side='left')
    p.event_kind=tk.StringVar(value='全部事件')
    picker=ttk.Combobox(head,textvariable=p.event_kind,width=11,state='readonly',
                        values=['全部事件','账户与授权','下单与成交','网络与行情','警告与错误'],font=font(14))
    picker.pack(side='right')
    picker.bind('<<ComboboxSelected>>',lambda e:p.render_events())
    divider(events)
    p.log=event_list(events)
    p.empty=tk.Canvas(p.log.master,bg=CARD,highlightthickness=0)
    p.empty.place(relwidth=1,relheight=1)
    p.empty.bind('<Configure>',lambda e:lock_art(p.empty,'等待账户验证' if not p.event_rows else '当前筛选条件下没有记录'))
    p.empty.bind('<Map>',lambda e:lock_art(p.empty,'等待账户验证' if not p.event_rows else '当前筛选条件下没有记录'))

def dark_window(win):
    win.configure(bg=BG)
    if win.tk.call('tk','windowingsystem')!='win32':return
    def set_title():
        try:
            import ctypes as ct
            hwnd=ct.c_void_p(int(win.wm_frame(),0))
            for attr,num in ((20,1),(35,0x241307),(36,0xfff6f1)):
                val=ct.c_int(num)
                ct.windll.dwmapi.DwmSetWindowAttribute(hwnd,attr,ct.byref(val),ct.sizeof(val))
        except (tk.TclError,AttributeError,OSError,ValueError):
            pass
    win.after_idle(set_title)


def banner(win, title, accent=CYAN):
    dark_window(win)
    band=tk.Frame(win,bg=NAV,padx=20,pady=14)
    band.pack(fill='x')
    label(band,'▰  BTC 5M QUANT',15,accent,True).pack(side='left')
    label(band,title,15,SOFT,True).pack(side='right')
    tk.Frame(win,bg=LINE,height=1).pack(fill='x')


class Dialogs:
    def __init__(self):
        self._notices=[]
        self._notice_window=None

    def post(self,level,title,message):
        """Queue a background result notification, never a confirmation."""
        accent={'info':CYAN,'warning':AMBER,'error':DOWN}[level]
        self._notices.append((title,message,accent))
        if len(self._notices)==1:
            self.root.after_idle(self._show_notice)

    def _show_notice(self):
        # On Windows a minimized owner may have coordinates (-32000, -32000).
        # Wait for restore before positioning a transient or accepting input.
        root=self.root
        if (root.state() in ('iconic','withdrawn') or not root.winfo_viewable()
                or root.grab_current() is not None
                or (self._notice_window is not None and self._notice_window.winfo_exists())):
            root.after(250,self._show_notice)
            return
        self._notice_window=self._open(*self._notices.pop(0),notice=True)
        if self._notices:
            root.after(250,self._show_notice)

    def showinfo(self,title,message,**kw):
        return self._open(title,message,CYAN,**kw)

    def showwarning(self,title,message,**kw):
        return self._open(title,message,AMBER,**kw)

    def showerror(self,title,message,**kw):
        return self._open(title,message,DOWN,**kw)

    def askyesno(self,title,message,**kw):
        return self._open(title,message,AMBER,confirm=True,**kw)

    def _open(self,title,message,accent,parent=None,confirm=False,trade=False,notice=False):
        owner=(parent or self.root).winfo_toplevel()
        previous=owner.grab_current()
        if previous is not None:owner=previous.winfo_toplevel()
        win=tk.Toplevel(owner)
        win.withdraw()
        win.title(title)
        win.transient(owner)
        win.resizable(False,False)
        banner(win,'实盘确认' if trade else '操作确认' if confirm else '系统提示',accent)
        content=tk.Frame(win,bg=CARD,padx=24,pady=19)
        content.pack(fill='both',expand=True)
        label(content,title,21,accent,True).pack(anchor='w',pady=(0,12))
        msg=label(content,str(message),16,TEXT,justify='left',wraplength=484,anchor='w')
        msg.pack(fill='x')
        if msg.winfo_reqheight()>min(335,owner.winfo_screenheight()*.4):
            msg.destroy()
            scroll=ttk.Scrollbar(content)
            text=tk.Text(content,wrap='char',bg=CARD,fg=TEXT,bd=0,highlightthickness=0,
                         font=font(15),width=59,height=14,spacing2=3,spacing3=5,yscrollcommand=scroll.set)
            text.insert('end',str(message))
            text.configure(state='disabled')
            scroll.configure(command=text.yview)
            scroll.pack(side='right',fill='y')
            text.pack(fill='both',expand=True)
        bottom=tk.Frame(win,bg=CARD,padx=18,pady=17)
        bottom.pack(fill='x')
        accepted=False
        def finish(value):
            nonlocal accepted
            accepted=value
            win.destroy()
        if confirm:
            button(bottom,'同意',lambda:finish(True),'End.' if trade else 'Accent.','right',width=9)
            default=button(bottom,'取消',lambda:finish(False),'','right',width=9)
        else:
            default=button(bottom,'知道了',lambda:finish(True),'Accent.','right',width=10)
        win.protocol('WM_DELETE_WINDOW',lambda:finish(False))
        win.bind('<Escape>',lambda _:finish(False))
        default.bind('<Return>',lambda _:finish(not confirm))
        win.update_idletasks()
        w=max(540,win.winfo_reqwidth())
        h=win.winfo_reqheight()
        x=owner.winfo_rootx()+(owner.winfo_width()-w)//2
        y=owner.winfo_rooty()+(owner.winfo_height()-h)//2
        win.geometry(f'{w}x{h}+{max(0,x)}+{max(0,y)}')
        win.deiconify()
        if notice and not confirm and not trade:
            return win
        win.grab_set()
        default.focus_set()
        try:win.wait_window()
        finally:
            if previous and previous.winfo_exists():previous.grab_set()
        return accepted


dialogs=Dialogs()
