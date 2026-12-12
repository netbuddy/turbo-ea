"""Generate CAS design diagrams at ``deploy/cas/`` (parent of this tools dir).

Run: python deploy/cas/tools/architecture_gen.py
SVG uses only the standard library. PNG requires CairoSVG (pip install cairosvg).
"""
from pathlib import Path
from html import escape

OUT = Path(__file__).resolve().parent.parent
INK, MUTED = '#172b4d', '#526579'
BLUE, TEAL, ORANGE = '#2563eb', '#087f8c', '#b65b12'

class Diagram:
    def __init__(self, width, height, title, subtitle):
        self.w, self.h = width, height
        self.s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title desc">', f'<title id="title">{escape(title)}</title><desc id="desc">{escape(subtitle)}</desc>', '<defs>']
        for color in [INK, BLUE, TEAL, ORANGE, MUTED]:
            self.s.append(f'<marker id="a{color[1:]}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0 L10 5 L0 10Z" fill="{color}"/></marker>')
        self.s.append('</defs>')
        self.rect(0, 0, width, height, '#f8fafc', '#f8fafc', 0)
        self.text(40, 50, title, 30, INK, True)
        self.text(40, 84, subtitle, 17, MUTED)
    def rect(self,x,y,w,h,fill='white',stroke='#cbd5e1',radius=12,dash=False):
        self.s.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" fill="{fill}" stroke="{stroke}" stroke-width="1.5"'+ (' stroke-dasharray="7 5"' if dash else '') + '/>')
    def text(self,x,y,text,size=18,color=INK,bold=False,anchor='start'):
        self.s.append(f'<text x="{x}" y="{y}" font-family="Noto Sans CJK SC, sans-serif" font-size="{size}" fill="{color}" font-weight="{700 if bold else 400}" text-anchor="{anchor}">{escape(text)}</text>')
    def line(self,points,color=INK,dash=False,arrow=True):
        self.s.append(f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="2"'+(' stroke-dasharray="6 5"' if dash else '')+(f' marker-end="url(#a{color[1:]})"' if arrow else '')+'/>')
    def card(self,x,y,w,h,title,lines,color=INK,fill='white',changed=False):
        self.rect(x,y,w,h,fill,color)
        self.text(x+20,y+33,title,21,color,True)
        if changed:
            self.text(x+w-18,y+31,'Δ',21,ORANGE,True,'end')
        for i, value in enumerate(lines):
            self.text(x+20,y+65+i*27,value,16,MUTED)
    def save(self,name):
        raw='\n'.join(self.s+['</svg>'])
        (OUT/f'{name}.svg').write_text(raw,encoding='utf-8')
        try:
            import cairosvg
        except ModuleNotFoundError:
            # SVG is the source of truth; PNG is an optional convenience.
            return
        cairosvg.svg2png(bytestring=raw.encode(), write_to=str(OUT/f'{name}.png'))


def architecture():
    d=Diagram(1600,1080,'Turbo EA × KIAM CAS · 部署架构','设计稿 v0.1  /  最小版目标架构  /  官方镜像不重建，扩展通过启动命令、只读挂载与环境变量加载')
    d.rect(380,125,780,690,'#eff6ff','#b7ccef',16,True)
    d.text(402,158,'Turbo EA 部署边界',20,BLUE,True)
    d.text(402,185,'edge / frontend / backend / db：四个容器',16,MUTED)
    d.rect(1190,125,370,690,'#fff8ef','#e5bc93',16,True)
    d.text(1210,158,'外部身份系统 · KIAM',20,ORANGE,True)
    d.card(40,265,280,250,'浏览器 / React SPA',[
        'SPA 下载后在用户电脑运行','页面导航 → edge','API 请求 → edge → backend','携带一次性 ST 回到应用','保存应用 JWT 与 marker'],BLUE,'white')
    d.card(420,265,240,170,'edge nginx',[
        '唯一对外入口','页面 → frontend','/api/* → backend'],INK)
    d.card(760,220,360,180,'frontend nginx :8080',[
        '静态文件：HTML / JS / CSS','Δ 挂载 frontend-nginx.conf','无 marker → 302 到 CAS 路由','有 marker → 返回 SPA'],TEAL,'#f0fdfa',True)
    d.card(760,510,360,265,'backend :8000',[
        'Δ 启动入口 cas_boot:app','Δ /opt/cas:ro + CAS 环境变量','Δ GET /api/v1/auth/cas','    无 ticket → 302 CAS-1','    有 ticket → CAS-2 校验','复用：本地用户 / 角色 / JWT / 审计','Δ marker 补丁 + 登出 URL'],BLUE,'white',True)
    d.card(420,610,240,165,'PostgreSQL',[
        'users / roles','邀请 / 审计 / 业务数据','最小版不新增表'],INK)
    d.card(1220,220,310,180,'CAS-1 · 登录 / 签发',[
        '浏览器访问 · HTTPS :10443','/sso/login · 指纹认证','签发 ST；维护 CAS TGC','/sso/logout · 应用主动登出'],ORANGE)
    d.card(1220,510,310,155,'CAS-2 · 校验 / 属性',[
        'backend 访问 · 内网 :27080','/sso/p3/serviceValidate','校验 ST + service → attributes'],ORANGE)
    d.line('320,345 420,345',BLUE)
    d.text(369,331,'HTTPS',15,BLUE,False,'middle')
    d.line('660,285 710,285 710,265 760,265',TEAL)
    d.text(710,245,'页面 / 静态资源',15,TEAL,False,'middle')
    d.line('660,390 700,390 700,555 760,555',BLUE)
    d.text(713,471,'/api/*',16,BLUE)
    d.line('760,690 660,690',INK)
    d.text(710,677,'ORM',15,MUTED,False,'middle')
    d.line('1120,570 1220,570',ORANGE)
    d.text(1170,549,'ST + service',14,ORANGE,False,'middle')
    d.line('1220,623 1120,623',ORANGE,True)
    d.text(1170,648,'用户属性',14,ORANGE,False,'middle')
    d.line('180,265 180,115 1175,115 1175,200 1375,200 1375,220',ORANGE)
    d.text(800,108,'浏览器 ↔ CAS-1：登录 / TGC；302 回 service?ticket=ST（由浏览器携带）',16,ORANGE,False,'middle')
    d.line('1375,400 1375,510',ORANGE,True,False)
    d.text(1390,442,'共享票据登记表',15,ORANGE)
    d.text(1390,467,'及用户数据',15,ORANGE)
    d.text(1210,720,'前提：两入口须认可同一张 ST',17,ORANGE,True)
    d.text(1210,751,'共享机制与协议须现场确认',16,MUTED)
    d.text(402,799,'实线 → 请求 / 调用    虚线 → 响应或共享依赖    Δ  容器运行时扩展',15,MUTED)
    d.rect(40,550,280,265,'white','#cbd5e1')
    d.text(60,583,'读图要点',20,INK,True)
    for i,t in enumerate(['frontend 不调用 backend','302 由浏览器继续导航','wrapper 与原 app 同进程','不是新增 CAS 容器','API 仍由 JWT + RBAC 鉴权','marker 仅控制页面跳转']):
        d.text(60,618+i*29,t,17,MUTED)
    d.card(40,845,740,190,'固定 service = Turbo EA 自己的回调地址',[
        'https://turbo-ea.example.com/api/v1/auth/cas','CAS-1 登录和 CAS-2 校验使用完全相同的 service 字符串','next 用服务端 state entry 保存，不拼进 service','CAS 只按邮箱匹配本地账号；未知用户回 /login，不自动建号'],BLUE)
    d.card(810,845,750,190,'会话与范围',[
        'access_token：Path=/api，真正的应用 JWT；marker：Path=/，仅 UX','TGC 仅属于 CAS 域；ST 一次性，不作为应用会话','本期：应用登出清 JWT + marker，再跳 CAS-1 /sso/logout','二期：CAS 反向 SLO；门户 / 嵌入图与 MCP 继续依赖 OIDC'],INK)
    d.save('architecture')


def sequence():
    d=Diagram(1600,1210,'Turbo EA × KIAM CAS · 登录时序','从未登录访问 /inventory 到 SPA 获得用户身份；时间从上往下。CAS-1 与 CAS-2 须共享票据。')
    xs=[130,455,805,1165,1470]
    titles=['浏览器 / SPA','frontend nginx','backend + 原 app','CAS-1','CAS-2']
    for x,title in zip(xs,titles):
        d.rect(x-110,125,220,55,'white','#cbd5e1')
        d.text(x,159,title,18,INK,True,'middle')
        d.line(f'{x},180 {x},1040','#526579',True,False)
    n=0
    def msg(a,b,y,label,color=BLUE,response=False):
        nonlocal n
        n+=1
        d.line(f'{xs[a]},{y} {xs[b]},{y}',color,response)
        d.text((xs[a]+xs[b])/2,y-11,f'{n:02d}  {label}',16,color,False,'middle')
    def phase(y,label):
        d.rect(40,y,1520,35,'#e8eef5','#e8eef5',5)
        d.text(58,y+24,label,17,INK,True)
    phase(200,'A · 页面入口：frontend 只检查 marker，API 由浏览器发起')
    msg(0,1,273,'GET /inventory（无 marker）')
    msg(1,0,325,'302 /api/v1/auth/cas?next=/inventory',TEAL,True)
    msg(0,2,377,'GET /api/v1/auth/cas?next=/inventory')
    msg(2,0,429,'生成 cas_state + 服务端 state entry；302 CAS-1 login?service=固定回调地址',BLUE,True)
    phase(458,'B · CAS 登录：浏览器接触 CAS-1；Turbo EA 后端访问 CAS-2')
    msg(0,3,531,'GET /sso/login?service=…；完成指纹认证（已有 TGC 可直接签 ST）',ORANGE)
    msg(3,0,583,'设置 CAS 域 TGC；302 service?ticket=ST',ORANGE,True)
    msg(0,2,635,'GET /api/v1/auth/cas?ticket=ST（带 cas_state）')
    msg(2,4,687,'GET serviceValidate：ticket + 相同 service + format=json',ORANGE)
    msg(4,2,739,'authenticationSuccess.attributes（失败则终止，不发 JWT）',ORANGE,True)
    phase(768,'C · 应用会话：CAS 校验完成后才查数据库；只匹配管理员预建的本地用户')
    d.rect(600,817,410,67,'#eff6ff','#b7ccef')
    d.text(620,843,'按邮箱匹配本地用户 → 停用检查 → 审计',17,BLUE,True)
    d.text(620,870,'不建号、不改角色；短 DB 会话并提交；随后 _issue_session',16,MUTED)
    msg(2,0,927,'设置 access_token + marker；清 cas_state；302 next_path',BLUE,True)
    msg(0,1,979,'GET /inventory（带 marker）→ 返回 HTML / JS',TEAL)
    msg(0,2,1031,'SPA：GET /api/v1/auth/me（JWT）→ 200 用户 / 权限')
    d.rect(40,1070,1520,100,'white','#cbd5e1')
    d.text(60,1102,'路由说明：图中浏览器 ↔ frontend / backend 的所有应用请求与响应均经 edge nginx 转发。',17,INK,True)
    d.text(60,1131,'edge 只按路径路由，故省略独立泳道；backend wrapper 与原 app 在同一进程，数据库细节见部署架构图。',16,MUTED)
    d.text(60,1157,'登出：POST /api/v1/auth/logout 清 JWT + marker → 浏览器跳 CAS-1 /sso/logout；CAS 反向 SLO 不在本期。',16,MUTED)
    d.save('login-sequence')

if __name__ == '__main__':
    architecture()
    sequence()
