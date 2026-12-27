"""Render publication tables from verified CSVs, independent of inference or private inputs."""
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import csv, html, os
HERE=Path(__file__).resolve().parent
DATA=HERE/'analysis'
GROUPS=[(p,m) for p in ('bird','spider') for m in ('32B','Gemma31B')]
M={'32B':'Qwen3','Gemma31B':'Gemma 4'}
P={'bird':'BIRD','spider':'Spider'}
def read(name):
    with (DATA/f'{name}.csv').open() as fp:return list(csv.DictReader(fp))
def idx(name,*keys):
    rows=read(name)
    data={tuple(x[k] for k in keys):x for x in rows}
    assert len(data)==len(rows)
    return data
def text(g):return P[g[0]]+' · '+M[g[1]]
def fmt(v,k):
    if k=='s':return v
    if k=='i':return f'{int(v):,}'
    if k=='d':return f'{int(v):+,}' if v else '0'
    scale=100 if k=='%' else 1
    n=(Decimal(str(v))*scale).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
    if k=='%':return str(n)+'%'
    return ('+' if k=='pp' and n>0 else '')+str(n)
def ci(x,strict=False):
    key='9875' if strict else ''
    return '['+fmt(x['lo'+key],'n')+', '+fmt(x['hi'+key],'n')+']'
def line(label,values,kinds,rank=None):
    if isinstance(kinds,str):kinds=[kinds]*len(values)
    assert len(kinds)==len(values)
    if rank is not None:
        best=max(values[rank:])
        wins=[i for i,x in enumerate(values) if i>=rank and x==best]
    else:wins=[]
    return dict(label=label,v=values,k=kinds,wins=wins)
def block(name,cols,rows,foot):
    assert all(len(r['v'])+1==len(cols) for r in rows)
    return dict(name=name,cols=cols,rows=rows,foot=foot)
def page(name,title,lead,blocks,end):
    return dict(name=name,title=title,lead=lead,blocks=blocks,end=end)
def pages():
    summary=idx('summary','panel','model','task','subset','arm')
    pairs=idx('contrasts','panel','model','task','subset','arm','base')
    paths=idx('path','panel','model','task','subset','arm','base')
    mode=idx('structure','panel','model','task','subset','safe')
    replay=idx('stability','panel','model','task','subset','safe')
    capacity=idx('capacity','panel','model','subset','fits')
    checks=idx('sensitivity','panel','model','task','subset','check','arm','base')
    def key(g,part):return (*g,'online' if part.startswith('agree') else 'main',part)
    def score(g,part,a):return summary[(*key(g,part),a)]
    def effect(g,part,a,b):return pairs[(*key(g,part),a,b)]
    def raw(g,part,a,field):return int(score(g,part,a)[field])
    def accuracy(part,arms,correct=False):
        rows=[]
        for g in GROUPS:
            n=raw(g,part,'C','n')
            vals=[raw(g,part,a,'hit') for a in arms]
            if not correct:vals=[v/n for v in vals]
            rows.append(line(text(g),[n,*vals],['i']+(['i'] if correct else ['%'])*len(vals),1))
        return rows
    def changes(part,a,b,adjusted=False):
        out=[]
        for g in GROUPS:
            z=effect(g,part,a,b)
            w,l=int(z['gain']),int(z['loss'])
            out.append(line(text(g),[w,l,w-l,float(z['pp']),ci(z,adjusted)],['i','i','d','pp','s']))
        return out
    def get(g,part='all',safe='1'):
        return mode[(*key(g,part),safe)]
    title='数据集与模型'
    heads=[title,'题数','直接交付','隐藏新增','题面取样','仅换字段','候选取样']
    dh=[title,'救回','改坏','净增题数','净增百分点','95% 区间']
    basic=['I','M','Q','B','C']
    nonempty='agree_nonempty'
    p1=page('主要检验','让取样器看到候选 SQL，最终能多答对多少题？',
        '在相同的 SQLite 快照上比较 Qwen3-32B 与 Gemma 4 31B IT。两种取样方式都让复核模型看到相同的原查询和执行反馈。只改变取样器能否根据候选 SQL 安排表列。',
        [block('01　全量准确率，统一使用原保护与回退规则',
            [title,'全量题数','直接交付','题面取样','仅换字段','候选取样'],
            accuracy('all',['I','safe_Q','safe_B','safe_C']),
            '直接交付沿用静态修复后的当前结果。题面取样依据题面和模式。仅换字段使用候选选出的表列，仍按题面排序。候选取样同时用候选确定表列和顺序。'),
         block('02　候选取样相对题面取样，四组预定主要比较',
            dh[:-1]+['98.75% 区间'],changes('all','safe_C','safe_Q',True),
            '按库配对重抽 4,000 次，区间单位为百分点。四次比较各给 98.75% 区间。净增等于救回减改坏，含未触发及无输出请求。'),
         block('03　同一比较的逐库方向与留一库范围',
            [title,'库数','净增库','净减库','持平库','留一库净增范围（点）'],
            [line(text(g),[n,w,l,n-w-l,'['+fmt(x['min_leave'],'pp')+', '+fmt(x['max_leave'],'pp')+']'],['i']*4+['s'])
             for g in GROUPS for x in [effect(g,'all','safe_C','safe_Q')]
             for n,w,l in [[int(x[k]) for k in ('dbs','net_win_dbs','net_loss_dbs')]]],
            '留一库时去掉该库的所有问题，再计算剩余题目的整体净增。范围反映对单库的敏感度，不能替代置信区间。')],
        'BIRD 为清洗训练集 55 库抽样，Spider 为公开测试 40 库，14 个 BIRD 保留库未用。粗体标记最高实测值。题目与 E13 相同，分数按单快照结果计。')
    p2=page('样例价值','把展示字段值的收益与候选规划的收益分开',
        '关闭额外保护，使隐藏组和两种取样组都获得一次复核机会。隐藏组只隐藏新增信息，仍能看到已有执行反馈。题面取样仍保留题面中的公开业务说明。',
        [block('04　无保护的全量正确率',heads,accuracy('all',basic),
            '仅换字段是分解用的中间条件。提供字段样例时，单次取样最多查看 6 张表，每表 24 列、192 行。展示上限为 5,300 个字符。'),
         block('05　题面取样相对隐藏新增证据',dh,changes('all','Q','M'),
            '衡量无需候选参与规划时，展示数据库样例对复核的贡献。样例会增加提示长度，实际 token 数并不相等。'),
         block('06　候选取样相对题面取样',dh,changes('all','C','Q'),
            '原候选与反馈、复核模型、字段样例格式和生成上限均保持一致。两侧都能改写 SQL。此处取消了表 01 中的额外保护。')],
        '表 05、06 的净增题数相加等于候选取样相对隐藏新增证据的总净增。辅助分析的 95% 区间均未做多重比较校正。')
    p3=page('选列与排序','候选 SQL 改了哪些信息，哪些只是换了顺序？',
        '先按取样计划比较表列集合，再固定候选选出的字段和值，改用题面排序。由此把全量带保护的净增拆成两部分。分解依赖这条固定路径。',
        [block('07　全量取样计划的变化（题数）',[title,'无探查','完全相同','只换顺序','表列变化','变化占比'],
            [line(text(g),[int(z[k]) for k in ('no_probe','same','order_only','changed_set')]+[int(z['changed_set'])/int(z['n'])],['i']*4+['%'])
             for g in GROUPS for z in [get(g)]],
            '最后一列为表列集合变化题数占该面板总题数的比例。按输入生成阶段统计，包含最终被保护规则拦截的复核。'),
         block('08　净增正确题数的来源',[title,'换字段救回','换字段改坏','字段净增','排序净增','合计'],
            [line(text(g),[int(z[k]) for k in ('set_gain','set_loss','set_net','order_net','net')],['i','i','d','d','d'])
             for g in GROUPS for z in [get(g)]],
            '字段净增为仅换字段减题面取样，排序净增为候选取样减仅换字段。字段变化会连带改变位置。两项合计为表 02 的全量净增。'),
         block('09　表列集合能发生变化的空间',[title,'全库表列放得下','超出上限','有效换字段','最多可救回','上限（点）'],
            [line(text(g),[int(capacity[(*g,'main',k)]['n']) for k in ('1','0')]+[int(z['active_set']),int(z['max_recoverable']),float(z['max_recoverable_pp'])],['i']*4+['pp'])
             for g in GROUPS for z in [get(g)]],
            '最后两列假定仅在字段集合确实改变且未提前停止的题中，把题面取样未答对、参考可核验的题全部救回且无误伤。')],
        '这里的上限只适用于已冻结的换字段路径。未限制排序、不同预算、不同探查器或新生成模型。按库大小分组是补充诊断。')
    p4=page('在线同答','两条查询已经得到相同非空答案，复核还有多大价值？',
        '先执行同一次首轮生成中前两条不同 SQL，要求二者都成功、带类型的行多重集和列数相同且至少返回一行。入组只用执行结果。直接交付保留第一条 SQL。',
        [block('10　非空同答题的准确率',heads,accuracy(nonempty,basic),
            '两个模型各用自己的候选，入组集合可以不同。一个值为零或 NULL 的单行结果属于非空。该专项沿用 E13 在线设置，不启用静态修复及额外保护。'),
         block('11　相对直接交付的救回和改坏（题数）',[title,'题面救回','题面改坏','题面净增','候选救回','候选改坏','候选净增'],
            [line(text(g),[v for a in ('Q','C') for r in [effect(g,nonempty,a,'I')]
                  for v in (int(r['gain']),int(r['loss']),int(r['after'])-int(r['before']))],['i','i','d']*2) for g in GROUPS],
            '救回与改坏都逐题计算。此处统计净多答对的题数，尚未给额外模型调用或 SQL 定价。'),
         block('12　非空同答时，候选取样相对题面取样',dh,changes(nonempty,'C','Q'),
            '同一组原始答案、同一复核预算。比较两种取样策略的增量。表 11 单独衡量是否值得启动复核。')],
        '在线结果按实际入组条件估计。没有比较同答与不同答题的触发优先级。空同答的计分和不确定性单列在附带明细中。')
    p5=page('共同错误','候选共同答错时，哪一步带来了纠错收益？',
        '与 E13 相同，先在全量、无保护的复核上评分，再根据原始 SQL 输出与可核验的非空参考结果分组。下列诊断使用参考答案，运行时不读取这些分组。',
        [block('13　原始查询结果无法经保序删列命中参考答案（答对题数）',heads,accuracy('missing',basic,True),
            '原始全池都不能仅删掉部分列得到参考答案。所有复核策略均可以提交一条新 SQL，直接交付可使用既有静态修复。'),
         block('14　其中，多条不同 SQL 全部成功且同错（答对题数）',heads,accuracy('strict_wrong',basic,True),
            '要求至少两条不同 SQL，全部执行结果相同。本表依赖参考判定，和只看执行反馈的表 10 分母不同。'),
         block('15　严格同错时，候选取样相对题面取样',dh,changes('strict_wrong','C','Q'),
            '两种策略都可能纠正共同错误。这里逐题扣除题面取样已经能取得的效果。')],
        '表 13–15 是机制诊断，不替代全量主检验。该分组不能用作在线触发规则，单快照执行一致也不证明两个查询语义等价。')
    p6=page('稳定性与开销','小分差有多稳定，两种取样实际付出了什么？',
        '全量带保护策略。按预定哈希抽取原文再推理，原先冻结的回答保留为主比较。复核输入、权重和解码上限相同，批次组成可能改变模型输出。',
        [block('16　同文重跑相对原候选取样（题数）',[title,'复核重跑','提案相同','交付值改变','正误改变','净增'],
            [line(text(g),[int(z[k]) for k in ('n','identical_action','answer_flip','right_flip','net')],['i']*4+['d'])
             for g in GROUPS for z in [replay[(*key(g,'all'),'1')]]],
            '提案相同指动作与 SQL 均一致。交付值按类型与行多重集比较。正误改变只计算得分翻转。重跑样本不能代替全部请求的多次独立重复。'),
         block('17　不同排除条件下，候选取样相对题面取样的净增（百分点）',[title,'全量','排除旧库表重叠','排除旧重放差异','仅可核验题'],
            [line(text(g),[float(effect(g,'all','safe_C','safe_Q')['pp'])]+[float(checks[(*key(g,'all'),s,'safe_C','safe_Q')]['pp'])
               for s in ('no_shared','no_drift','verified')],'pp') for g in GROUPS],
            '三项排除条件分别应用。旧重放差异指此前 E12 和 E13 的执行核对。所有主比较都保留未交付和参考不可核验的题。'),
         block('18　每题平均收费 SQL 和总 token 数',[title,'题面 SQL','候选 SQL','题面 token','候选 token'],
            [line(text(g),[float(score(g,'all',a)['mean_sql']) for a in ('safe_Q','safe_C')]+
                 [round(float(score(g,'all',a)['mean_tokens'])) for a in ('safe_Q','safe_C')],['n','n','i','i']) for g in GROUPS],
            '计首轮和复核的输入、思考和输出。SQL 包含失败和探查，单题不超过四次。合并探查的一条 SQL 可能读多张表。')],
        '两种样例探查均剔除不展示的筛选和连接检查。原候选样例复核文本逐题对齐。调用数、SQL 条数与实际时延属于不同指标。')
    overlap=idx('overlap','panel','model')
    pooled=idx('paired_average','panel','arm','base')
    p7=page('补充核对','两条路径救回了同一批问题吗？',
        '看到四组主结果后追加的描述性分析。先在无保护全量题中核对新增正确来自哪些题，再把同题两模型的增量配对平均，检查主要比较的总体量级。',
        [block('19　相对隐藏新增证据的净增（题数）',[title,'题面救回','题面改坏','题面净增','候选救回','候选改坏','候选净增'],
            [line(text(g),[int(overlap[g][k]) for k in ('Q_gain','Q_loss','Q_net','C_gain','C_loss','C_net')],['i','i','d']*2) for g in GROUPS],
            '两种方法分别与隐藏组比较。净增相等时，救回和改坏的具体题目仍可能不同。这里与表 04 一样关闭额外保护。'),
         block('20　隐藏组未答对、后来答对的题',[title,'两者救回','仅题面救回','仅候选救回','候选救回中共同占比'],
            [line(text(g),[int(x[k]) for k in ('common_gain','only_Q_gain','only_C_gain')]+[int(x['common_gain'])/int(x['C_gain'])],
             ['i','i','i','%']) for g in GROUPS for x in [overlap[g]]],
            '占比分母为候选取样相对隐藏组救回的题数，不扣除改坏题。前两表均以既有 SQL 的执行摘要和复核机会为共同条件。'),
         block('21　全量带保护结果的配对平均（百分点）',['数据集','题数','字段净增','排序净增','合计','合计的 95% 区间'],
            [line(label,[int(z['n']),float(pooled[p,'safe_B','safe_Q']['pp']),float(pooled[p,'safe_C','safe_B']['pp']),
                   float(z['pp']),ci(z)],['i','pp','pp','pp','s'])
             for p,label in [('bird','BIRD'),('spider','Spider'),('equal_panel','两数据集等权')] for z in [pooled[p,'safe_C','safe_Q']]],
            '每题先平均两个模型的净增。每个数据集内按库独立重抽，最后对两数据集等权平均。数值分别取整，分项与合计末位可能有差异。')],
        '补充区间未经多重比较校正，不能替代预定主检验。两模型共用题面，问题总数仍为 4,195。')
    return [p1,p2,p3,p4,p5,p6,p7]

NAVY='#143551'
TEAL='#006C63'
SOFT='#E3F5F0'
TEXT='#31475B'
MUTED='#465D71'
BAND='#F2F7FA'
NUMFORMAT={'i':'#,##0','d':'+#,##0;-#,##0;0','pp':'+0.00;-0.00;0.00','n':'0.00','s':'General','%':'0.00%'}

def html_table(t):
    es=html.escape
    def hdr(x):return '<th>'+es(x)+'</th>'
    headers='<thead><tr>'+''.join(map(hdr,t['cols']))+'</tr></thead>'
    data=[]
    for r in t['rows']:
        cells=['<tr>'+hdr(r['label'])]
        for i,(v,k) in enumerate(zip(r['v'],r['k'],strict=True)):
            val=es(fmt(v,k))
            if i in r['wins']:val='<b>'+val+'</b>'
            cells.append('<td>'+val+'</td>')
        cells.append('</tr>')
        data.append(''.join(cells))
    n,title=t['name'].split('　')
    return ('<section><h2><span>'+es(n)+'</span>'+es(title)+'</h2><div class="frame"><table>'+headers+
            '<tbody>'+''.join(data)+'</tbody></table></div><aside>'+es(t['foot'])+'</aside></section>')

def to_html(pages):
    css="""
    @page{size:A4;margin:0}
    *{box-sizing:border-box}
    body{margin:0 auto;background:#edf3f7;color:#143551;font-family:"DejaVu Sans","Microsoft YaHei","Droid Sans Fallback",sans-serif;
      font-variant-numeric:tabular-nums;-webkit-print-color-adjust:exact;print-color-adjust:exact}
    article{max-width:910px;margin:18px auto;padding:40px 48px;background:white}
    header{border-bottom:1.6px solid #006c63;padding:0 0 10px;display:flex;align-items:center;justify-content:space-between;
        color:#006c63;font-size:12px;font-weight:bold}
    header strong{letter-spacing:1.4px}header span{font-size:11.5px;color:#425b72}
    h1{font-size:23px;line-height:1.4;margin:18px 0 8px}
    p{font-size:14px;line-height:1.65;margin:0;color:#31475b}
    main{display:flex;flex-direction:column;justify-content:space-evenly;gap:26px;padding:27px 0}
    section{break-inside:avoid}
    h2{color:#143551;font-size:15px;margin:0 0 8px;line-height:1.45}
    h2 span{margin-right:9px;color:#006c63;font-size:14px}
    .frame{overflow-x:auto}
    table{width:100%;border-spacing:0;border-collapse:collapse;line-height:1.3;font-size:12.5px;color:#31475b}
    th,td{padding:7px 8px;text-align:right;white-space:nowrap;border-bottom:1px solid #d9e3eb}
    th:first-child{text-align:left}
    thead th{background:#143551;color:white;font-size:12px;font-weight:bold;padding:8px}
    tbody th{color:#143551;font-weight:normal}
    tbody tr:nth-child(even){background:#f2f7fa}
    tbody tr:hover{background:#e3f5f0}
    b{color:#006c63;font-weight:700}
    aside,footer{font-size:12px;line-height:1.6;color:#465D71}
    aside{margin-top:8px}
    footer{border-top:1px solid #beccd8;padding-top:9px;font-size:11.7px}
    @media screen and (max-width:720px){article{padding:24px 15px;margin:10px auto}h1{font-size:19px}
      th,td{padding:6px}th:first-child{position:sticky;left:0;background:#f2f7fa}thead th:first-child{background:#143551}header span{font-size:10px}}
    @media print{body{background:white}article{width:210mm;height:296.6mm;max-width:none;padding:11mm 13mm 9.5mm;
      break-after:page;display:flex;flex-direction:column;margin:0}
      article:last-child{break-after:auto}main{flex:1;gap:14px;padding:8px 0}.frame{overflow:visible}}
    """
    doc=['<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>EviRoute · E14 候选规划的独立贡献</title><style>'+css+'</style><body>']
    for i,p in enumerate(pages,1):
        doc.append(f'<article><header><strong>EVIROUTE　/　E14</strong><span>{p["name"]}　　 {i:02} / {len(pages):02}</span></header>')
        doc.append('<h1>'+html.escape(p['title'])+'</h1><p>'+html.escape(p['lead'])+'</p>')
        doc.append('<main>'+''.join(map(html_table,p['blocks']))+'</main>')
        doc.append('<footer>'+html.escape(p['end'])+'</footer></article>')
    doc.append('</body></html>')
    (HERE/'index.html').write_text(''.join(doc))

def to_pdf(pages):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ.get('CHROMIUM') or None,headless=True,args=['--disable-dev-shm-usage'])
        tab=browser.new_page(viewport=dict(width=390,height=844))
        tab.goto((HERE/'index.html').as_uri())
        assert tab.evaluate('document.body.scrollWidth')<=390
        tab.emulate_media(media='print')
        assert tab.evaluate("Array.from(document.querySelectorAll('article,th,td,.frame')).every(el=>el.scrollWidth<=el.clientWidth+1 && el.scrollHeight<=el.clientHeight+1)")
        tab.pdf(path=HERE/'tables.pdf',print_background=True,prefer_css_page_size=True)
        browser.close()

def to_xlsx(pages):
    import xlsxwriter
    book=xlsxwriter.Workbook(HERE/'tables.xlsx')
    book.set_properties(dict(title='EviRoute · E14 候选规划的独立贡献',author='EviRoute'))
    def style(bg,fg,size=10,bold=False,align='left',wrap=False,k='s'):
        return book.add_format(dict(font_name='Microsoft YaHei',font_size=size,font_color=fg,bold=bold,
              valign='vcenter',bg_color=bg,align=align,indent=1,text_wrap=wrap,num_format=NUMFORMAT[k]))
    kicker=style(TEAL,'#FFFFFF',10,True)
    big=style('#FFFFFF',NAVY,16,True)
    mid=style('#FFFFFF',NAVY,12,True)
    lead=style(SOFT,TEXT,11,False,'left',True)
    note=style('#FFFFFF',MUTED,10,False,'left',True)
    foot=style(BAND,MUTED,10,False,'left',True)
    header=[style(NAVY,'#FFFFFF',10,True),style(NAVY,'#FFFFFF',10,True,'right')]
    cache={}
    def f(kind,odd=False,win=False,left=False):
        k=kind,odd,win,left
        if k not in cache:
            cache[k]=style(SOFT if win else BAND if odd else '#FFFFFF',TEAL if win else TEXT,
                      10,win,'left' if left else 'right',False,kind)
        return cache[k]
    for i,p in enumerate(pages,1):
        ws=book.add_worksheet(p['name'])
        ws.set_tab_color(TEAL)
        ws.hide_gridlines(2)
        ws.set_portrait()
        ws.set_paper(9)
        ws.fit_to_pages(1,1)
        ws.set_margins(.28,.28,.35,.35)
        ws.set_zoom(90)
        ws.center_horizontally()
        n=max(len(t['cols']) for t in p['blocks'])
        ws.set_column(0,0,24)
        ws.set_column(1,n-1,17.4)
        ws.set_column(n-1,n-1,21)
        row=0
        def put(label,form,h):
            nonlocal row
            ws.merge_range(row,0,row,n-1,label,form)
            ws.set_row(row,h)
            row+=1
        put('EVIROUTE　/　E14　　·　　'+str(i).zfill(2)+'　'+p['name'],kicker,23)
        put(p['title'],big,36)
        put(p['lead'],lead,49)
        for t in p['blocks']:
            put(t['name'],mid,34)
            extra=n-len(t['cols'])
            sizes=[1+(extra//2)]+[1]*(len(t['cols'])-2)+[1+(extra+1)//2]
            def put_row(data,forms,h):
                nonlocal row
                col=0
                for d,form,width in zip(data,forms,sizes,strict=True):
                    if width==1:ws.write(row,col,d,form)
                    else:ws.merge_range(row,col,row,col+width-1,d,form)
                    col+=width
                assert col==n
                ws.set_row(row,h)
                row+=1
            put_row(t['cols'],[header[0]]+[header[1]]*(len(sizes)-1),23)
            for j,r in enumerate(t['rows']):
                forms=[f('s',j%2,left=True)]+[f(kind,j%2,k in r['wins']) for k,kind in enumerate(r['k'])]
                put_row([r['label'],*r['v']],forms,22)
            put(t['foot'],note,40)
        put(p['end'],foot,42)
        ws.print_area(0,0,row-1,n-1)
        ws.freeze_panes(1,1)
    for name in ['summary','contrasts','structure','path','stability','sensitivity','bydb','capacity','overlap','paired_average','records']:
        ws=book.add_worksheet(name)
        ws.set_tab_color(NAVY)
        ws.hide_gridlines(2)
        ws.freeze_panes(1,2)
        ws.set_zoom(85)
        rows=read(name)
        headers=list(rows[0])
        ws.write_row(0,0,headers,header[0])
        for j,key in enumerate(headers):
            ws.set_column(j,j,max(13,len(key)+5,min(38,max(len(row[key]) for row in rows)+5)))
        for i,r in enumerate(rows,1):
            for j,k in enumerate(headers):
                v=r[k]
                if not v:continue
                if k not in ('panel','model','task','subset','arm','base','db','check','draft','review','kind'):
                    v=float(v) if '.' in v else int(v)
                ws.write(i,j,v,f('s',i%2,left=isinstance(v,str)))
        ws.autofilter(0,0,len(rows),len(headers)-1)
        ws.set_landscape()
        ws.fit_to_pages(1,0)
        ws.repeat_rows(0)
    book.close()

if __name__=='__main__':
    data=pages()
    to_html(data)
    if os.environ.get('EXPORT')=='1':
        to_xlsx(data)
        to_pdf(data)
