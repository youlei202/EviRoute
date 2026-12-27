"""Render publication tables from verified CSVs, independent of inference or private inputs."""
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import csv, html, os
HERE=Path(__file__).resolve().parent
DATA=HERE/'analysis'
GROUPS=[(p,m) for p in ('bird','spider') for m in ('32B','Gemma31B')]
M={'32B':'Qwen3','Gemma31B':'Gemma 4'}
P={'bird':'BIRD','spider':'Spider'}
PAIRS=['pair_first','pair_masked','pair_profile','pair_joint','pair_selective']
MAIN=['incumbent','masked','safe_profile','safe_joint','selective']
AUTH=['FEQ','SQLPrompt','ExpeSQL','Freq','Vote','Refine']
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
    contrasts=idx('contrasts','panel','model','task','subset','arm','base')
    matched=idx('matched','panel','subset','arm','base')
    funnel=idx('funnel','panel','model')
    def score(g,k,a):
        return summary[(*g,'online' if a.startswith('pair_') else 'main',k,a)]
    def effect(g,k,a,b):
        return contrasts[(*g,'online' if a.startswith('pair_') else 'main',k,a,b)]
    def total(g,k,a,key):return int(score(g,k,a)[key])
    def accuracy(g,k,a):return total(g,k,a,'hit')/total(g,k,a,'n')
    def accuracy_rows(k,arms):
        return [line(text(g),[total(g,k,arms[0],'n')]+[accuracy(g,k,a) for a in arms],['i']+['%']*len(arms),1) for g in GROUPS]
    def delta_rows(k,a,b,strict):
        rows=[]
        for g in GROUPS:
            x=effect(g,k,a,b)
            gain,loss=int(x['gain']),int(x['loss'])
            rows.append(line(text(g),[gain,loss,gain-loss,float(x['pp']),ci(x,strict)],['i','i','d','pp','s']))
        return rows
    def intersect(a,b):
        rows=[]
        for p in ('bird','spider'):
            x=matched[p,'agree_nonempty',a,b]
            rows.append(line(P[p],[int(x['n']),float(x['qwen_pp']),float(x['gemma_pp']),float(x['delta_pp']),ci(x)],['i','pp','pp','pp','s']))
        return rows
    def count_rows(k):
        def counts(g):
            vals=[total(g,k,a,'hit') for a in PAIRS]
            return line(text(g),[total(g,k,PAIRS[0],'n'),*vals],'i',1)
        return [counts(g) for g in GROUPS]
    leader='数据集与模型'
    heads=[leader,'题数','直接返回','隐藏新增','字段样例','完整检查','选择性展示']
    changes=[leader,'新增正确','失去正确','净增题数','净增百分点','98.75% 区间']
    p1=page('非空同答','两条 SQL 得到相同的非空结果后，还值得调查吗？',
        'Qwen3-32B 与 Gemma 4 31B IT 各自生成候选。先在 SQLite 执行前两条不同的 SQL。两条都成功、结果一致、列数相同且至少返回一行时，比较直接返回和继续调查。',
        [block('01　各模型非空同答题的准确率',heads,accuracy_rows('agree_nonempty',PAIRS),
               '复核共用两条执行摘要。隐藏组只隐藏新增信息，样例组看字段取值，完整组再看筛选值和连接检查。选择性展示根据冻结的信号决定展示范围。'),
         block('02　完整检查相对直接返回',changes,delta_rows('agree_nonempty','pair_joint','pair_first',True),
               '此处合计了再推理和新增证据的影响。新增正确与失去正确逐题配对。净增题数除以该组总题数得到百分点变化。'),
         block('03　完整检查相对字段样例',changes,delta_rows('agree_nonempty','pair_joint','pair_profile',True),
               '两组共享同一条探查 SQL、一次复核和至多一次新查询，区别在于是否展示筛选及连接检查。每题最多执行四条只读 SQL，失败和探查均计入。')],
        '按数据库配对重抽 4,000 次，表 02–03 给出四项对照的校正区间。Qwen 分层来自事后分析，Gemma 在生成前固定。粗体标记行内最高实测值。')
    paired_cols=['数据集','共同题数','Qwen3','Gemma 4','两者之差','95% 区间']
    p2=page('同题对照','同一批问题上，复核收益能否跨模型复现？',
        '生成的候选会改变同答题的组成。表 05、06 只比较两个模型均满足非空同答条件的同一批问题。每个模型仍使用自己的 SQL 和执行反馈。',
        [block('04　从全部问题到非空同答',[leader,'全部','两条不同','均执行成功','结果一致','空同答','非空同答'],
            [line(text(g),[int(funnel[g][k]) for k in ('n','distinct_pair','both_executed','agree','agree_empty','agree_nonempty')],'i') for g in GROUPS],
            '结果一致要求带类型的行多重集及列数相同。零行计为空，单行的数字零或 NULL 计为非空。是否同答完全由运行时可见结果决定。'),
         block('05　共同题上，完整检查相对直接返回的净增（百分点）',paired_cols,intersect('pair_joint','pair_first'),
            '两者之差为 Gemma 的净增减去 Qwen 的净增。按同一数据库整组配对重抽，保留两个模型在相同请求上的相关性。'),
         block('06　共同题上，完整检查相对字段样例的净增（百分点）',paired_cols,intersect('pair_joint','pair_profile'),
            '只对共同题估计模型之间的增益差。区间跨零说明未能确定差异方向，不能据此认定两种模型等效。')],
        '本页的比较控制问题集合。模型更换同时改变分词、对话模板、生成的 SQL 和实际开销。每个模型的同答题来自同一次首轮生成，两个候选并不独立。')
    p3=page('复核分解','额外一次推理、字段样例和关系检查各贡献多少？',
        '将同一套复核逐步拆开。四种复核策略看到相同的原始 SQL、执行反馈和同答事实。所有受控比较都保留允许返回空表的题目。',
        [block('07　非空同答题的净增正确题数',[leader,'仅复核','再给样例','再给检查','合计','95% 区间（点）'],
           [line(text(g),[h[1]-h[0],h[2]-h[1],h[3]-h[2],h[3]-h[0],
            ci(effect(g,'agree_nonempty','pair_joint','pair_first'))],['d','d','d','d','s'])
            for g in GROUPS for h in [[total(g,'agree_nonempty',a,'hit') for a in PAIRS[:4]]]],
           '前三列分别为隐藏组减直接返回、字段样例减隐藏组、完整检查减字段样例。相加得到完整检查相对直接返回的净增。区间对应合计的百分点变化。'),
         block('08　空同答题的答对数',heads,count_rows('agree_empty'),
           '空同答由原始 SQL 返回零行判定。BIRD 这批可核验参考答案中没有空表，Spider 有合法空表。因此 BIRD 的空同答收益不可直接外推。'),
         block('09　全部同答题的准确率',heads,accuracy_rows('agree',PAIRS),
           '本表包含空同答和非空同答，不能用于判断同答题比不同答题更值得触发。三个证据组均实际支付探查，隐藏组只隔离可见内容。')],
        '每题只判定是否精确答对。原本正确但被改坏会抵消新增正确。在线任务独立于全量静态修复和回退保护。')
    p4=page('全量准确率','保留所有问题，比较固定展示与选择性展示',
        '重做 E12 全量实验。两种模型使用相同的题目、数据库和评分器。表 10 后三列运行同一套静态修复、探查、保护和回退规则，只改变展示策略。',
        [block('10　全量准确率',[leader,'题数','旧版','隐藏新增','字段样例','完整检查','选择性展示'],accuracy_rows('all',MAIN),
           '旧版只做首轮生成与静态修复。隐藏组允许再次推理，不展示新增信息且未加保护。后三列直接复验 E12 的表 6。'),
         block('11　选择性展示相对字段样例',changes,delta_rows('all','selective','safe_profile',True),
           '本表与表 12 采用按库配对的四重比较区间。实际模型调用、输入和解码长度会影响开销。'),
         block('12　选择性展示相对完整检查',changes,delta_rows('all','selective','safe_joint',True),
           '仅读取一部分检查结果不代表省下相应 SQL 的执行。多个检查合并为一次探查，SQL 条数不等于引擎工作量。')],
        'BIRD 为官方清洗训练集 55 库抽样，Spider 为 1.0 公开测试 40 库。参考不可核验题保留在分母。单快照结果不直接对应官方榜单。')
    p5=page('成本与基线','候选选择、复核成本和证据消融',
        '六个文献组件只从同一轮候选中挑选答案。模型复核可以再生成一条 SQL。表 13 只统计纯选择步骤，表 14–15 分别核对证据收益和调用成本。',
        [block('13　原池选择组件准确率',[leader,*AUTH],
           [line(text(g),[accuracy(g,'all',a) for a in AUTH],'%',0) for g in GROUPS],
           '六项均不包含论文完整流水线。比较选择与重写的成绩时，不能忽略两者的模型调用次数及可用动作不同。'),
         block('14　全量题中提供字段样例相对隐藏新增证据的变化',changes[:-1]+['95% 区间'],delta_rows('all','profile','masked',False),
           '两边均不加保护，保持相同首轮执行前缀、探查及复核上限。与表 10 的带保护样例分开计分。'),
         block('15　非空同答时的平均总 token 数',heads,
           [line(text(g),[total(g,'agree_nonempty','pair_first','n')]+[round(total(g,'agree_nonempty',a,'tokens')/total(g,'agree_nonempty',a,'n')) for a in PAIRS],'i') for g in GROUPS],
           '计首轮和复核的输入、输出与思考 token。直接返回调用一次模型，另四组各调用两次。不同分词器的 token 不能直接视为相同费用。')],
        '题级命中、平均成本和各库同答结果见 analysis 目录。题面公开，模型可能见过相关语料。14 个 BIRD 保留库未用于本次实验。')
    fixed=idx('fixed_summary','panel','review','subset','arm')
    diffs=idx('fixed_differences','panel','subset','arm','base')
    def fixed_effect(a,b):
        return [line(P[p],[int(x['n']),float(x['qwen_pp']),float(x['gemma_pp']),float(x['delta_pp']),ci(x)],['i','pp','pp','pp','s'])
                for p in ('bird','spider') for x in [diffs[p,'agree_nonempty',a,b]]]
    def fixed_acc(g):
        rows=[fixed[(*g,'agree_nonempty',a)] for a in PAIRS]
        n=int(rows[0]['n'])
        return line(text(g),[n,*[int(r['hit'])/n for r in rows]],['i']+['%']*5,1)
    p6=page('固定草案','固定同一批 SQL 和证据，只换复核模型',
        '补充对照固定 Gemma 生成的两条 SQL、执行结果和复核文本。两条查询都返回相同非空结果后，分别让 Qwen 和 Gemma 决定是否改写。下表的模型名只表示复核者。',
        [block('16　固定 Gemma 草案后的复核准确率',heads,[fixed_acc(g) for g in GROUPS],
             '两行中的直接返回完全相同。两个复核者获得相同的任务文本，各自使用官方对话模板。选择性展示复用相同的值与连接信号。'),
         block('17　完整检查相对直接返回的净增（百分点）',paired_cols,fixed_effect('pair_joint','pair_first'),
             '按题计算两个复核者各自的净增，再用 Gemma 减 Qwen。按数据库整组配对重抽，区间对应两种净增之差。'),
         block('18　完整检查相对字段样例的净增（百分点）',paired_cols,fixed_effect('pair_joint','pair_profile'),
             '本页覆盖所有 Gemma 非空同答题。表 05、06 只看两边均满足条件的题，各模型使用自己的候选。两组比较的分母和输入不同。')],
        '补充实验在首轮输出后、正式评分前加入。95% 区间未调整多重比较。固定 SQL 可减少首轮候选带来的干扰，模型分词和模板仍可能影响结果。')
    def diagnostic(k):
        ans=[]
        for g in GROUPS:
            x=effect(g,k,'profile','masked')
            ans.append(line(text(g),[int(x['n']),int(x['before']),int(x['after']),int(x['gain'])-int(x['loss']),
                                      float(x['pp']),ci(x)],['i','i','i','d','pp','s']))
        return ans
    diag_head=[leader,'题数','隐藏答对','样例答对','净增题数','净增百分点','95% 区间']
    space=idx('suitability','panel','model','task')
    def room(g):
        x=space[(*g,'main')]
        n,a,b,r,l=[int(x[k]) for k in ('n','only_sample','only_joint','recovered','broken')]
        assert r-l==int(x['selective'])-int(x['sample']) and b==int(x['union'])-int(x['sample'])
        return line(text(g),[a,b,r,l,r-l,100*b/n],['i','i','i','i','d','pp'])
    p7=page('共同错误','原始候选一起答错时，字段样例能提供多少帮助？',
        '表 19、20 事后使用参考答案分组，复核时沿用表 14 的输入和预算。表 21 回到全量，估计只在样例与完整检查的既有输出之间选择，最多能提高多少准确率。',
        [block('19　原始查询结果中找不到参考答案',diag_head,diagnostic('missing'),
            '只看可核验且非空的参考结果。即便允许从原始结果中保持列顺序删列，也无法还原参考答案。隐藏组和样例组都可重写 SQL。'),
         block('20　其中，所有不同的原始 SQL 都得到同一错误结果',diag_head,diagnostic('strict_wrong'),
            '表 19 的子集，至少两条不同 SQL 且全部成功，结果按带类型的行多重集比较。这里的严格同错需要事后判分，不能直接用来触发调查。'),
         block('21　全量题中，选择性展示相对固定字段样例的改进空间',
            [leader,'样例独赢','完整独赢','救回','改坏','实际净增','上限（点）'],[room(g) for g in GROUPS],
            '前五列单位为题。若逐题预知正误，最多能救回完整检查独赢的全部题，并避免改坏。上限为完整独赢题数占该面板总题数的百分比。')],
        '表 19、20 使用无保护的复核，区间未校正多重比较。表 21 使用与表 10 相同的保护，只约束这两份冻结输出之间的选择。')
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
    doc=['<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>EviRoute · E13 跨模型比较</title><style>'+css+'</style><body>']
    for i,p in enumerate(pages,1):
        doc.append(f'<article><header><strong>EVIROUTE　/　E13</strong><span>{p["name"]}　　 {i:02} / {len(pages):02}</span></header>')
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
    book.set_properties(dict(title='EviRoute · E13 跨模型验证',author='EviRoute'))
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
        put('EVIROUTE　/　E13　　·　　'+str(i).zfill(2)+'　'+p['name'],kicker,23)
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
    for name in ['summary','contrasts','matched','controls','online_bydb','pool','funnel','suitability','fixed_summary','fixed_differences','fixed_contrasts']:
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
                if k not in ('panel','model','task','subset','arm','base','db','check','draft','review'):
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
