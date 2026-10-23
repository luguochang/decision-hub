"""离线报告使用系统字体与内联样式，不请求字体或远端资源。"""

STYLE = """
:root{color-scheme:light;
font-family:system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
color:#24323d;background:#f5f6f8;font-size:15px;line-height:1.65}
*{box-sizing:border-box}body{margin:0}header,main,footer{max-width:1140px;margin:auto;padding:24px}
header{display:flex;align-items:center;justify-content:space-between;padding-bottom:0;gap:16px}
.brand{font-weight:750;letter-spacing:.06em;color:#173e40}.muted,small{color:#647480}
h1,h2,h3,p{margin-top:0}h1{font-size:2.1rem;line-height:1.25;margin-bottom:12px}
h2{font-size:1.25rem;color:#173e40}h3{font-size:1.05rem}.card,section,details.audit{
background:#fff;border:1px solid #e1e6eb;border-radius:12px;padding:24px;margin-bottom:20px}
.hero{border-top:5px solid #214f4e}
.hero-top,.grid{display:grid;gap:18px;grid-template-columns:1fr 1fr}
.probabilities{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:22px 0}
.prob{background:#f3f7f6;border-radius:9px;padding:16px}.prob strong{display:block;font-size:1.8rem;
color:#173e40;line-height:1.4}.tag{display:inline-block;background:#e9f1ee;color:#214f4e;
border-radius:5px;padding:3px 9px;font-size:.82rem;margin-right:6px}
.warning{background:#faf5e9;color:#685724}
.decision{font-size:1.25rem;font-weight:700;color:#173e40}.note{padding:14px;background:#f6f8f9;border-radius:8px}
ul,ol{padding-left:22px;margin:10px 0}li{margin:7px 0}blockquote{margin:10px 0;padding:10px 15px;
border-left:3px solid #b8cec5;background:#f7faf8;white-space:pre-wrap;overflow-wrap:anywhere}
a{color:#245e59;text-decoration:underline;text-underline-offset:3px}a:focus-visible,summary:focus-visible{
outline:3px solid #80a99b;outline-offset:3px}summary{cursor:pointer;font-weight:650;color:#173e40}
details[open]>summary{margin-bottom:16px}table{border-collapse:collapse;width:100%;margin:12px 0}
th,td{text-align:left;vertical-align:top;border-bottom:1px solid #e7ecef;padding:10px 8px}
th{font-size:.85rem;color:#647480}code,pre{font-family:ui-monospace,Consolas,monospace;font-size:.85rem}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f5f7f8;padding:14px;border-radius:7px}
.wrap{overflow-wrap:anywhere}.scroll{overflow:auto}
dt{font-size:.85rem;color:#647480}dd{margin:0 0 10px}
.evidence-item{padding:15px 0;border-bottom:1px solid #e7ecef}.evidence-item:last-child{border:0}
footer{font-size:.85rem;padding-top:0}.raw{font-family:ui-monospace,Consolas,monospace;font-size:.82rem}
@media(max-width:720px){header,main,footer{padding:16px}.grid,.hero-top{grid-template-columns:1fr}
h1{font-size:1.65rem}.prob{padding:10px}.prob strong{font-size:1.4rem}
section,.card,details.audit{padding:18px}
table{font-size:.85rem}.probabilities{gap:7px}}
@media print{body{background:#fff}header,main,footer{max-width:none;padding:10px}
section,.card{break-inside:avoid}
details.audit{break-before:page}a{color:inherit}.prob{border:1px solid #ddd}}
"""
