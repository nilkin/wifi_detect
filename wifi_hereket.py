#!/usr/bin/env python3
"""WiFi siqnalına (RSSI) əsasən təxmini hərəkət göstəricisi. Linux və Android (Termux) üçün.

  python3 wifi_hereket.py

Sonra brauzerdə: http://127.0.0.1:8765
Əlavə Python paketi lazım deyil. Data kompüterdən kənara çıxmır.
"""
import argparse
import json
import os
import re
import shutil
import signal
import statistics
import subprocess
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HZ = 10                # saniyədə ölçmə sayı
WINDOW = 2 * HZ        # dəyişkənlik son 2 saniyəyə görə hesablanır
CALIBRATION = 15 * HZ  # kalibrasiya 15 saniyə çəkir
MAX_THRESHOLD = 2.0    # dB; hədd bundan yüksək çıxırsa, kalibrasiya vaxtı hərəkət olub
HOLD = 1.5             # hərəkət bitəndən sonra göstəricinin saxlanması, saniyə

# Android siqnal gücünü təxminən 3 saniyədən bir yeniləyir, ona görə ölçmə yavaş,
# pəncərələr uzundur: 15 saniyəlik dəyişkənlik, 60 saniyəlik kalibrasiya
ANDROID = {"hz": 1, "window": 15, "calibration": 60, "hold": 4}
TERMUX = "termux-wifi-connectioninfo"


def find_interface():
    base = "/sys/class/net"
    if not os.path.isdir(base):
        return None
    names = [n for n in sorted(os.listdir(base))
             if os.path.isdir(f"{base}/{n}/wireless") or os.path.exists(f"{base}/{n}/phy80211")]
    for name in names:
        try:
            with open(f"{base}/{name}/operstate") as f:
                if f.read().strip() == "up":
                    return name
        except OSError:
            pass
    return names[0] if names else None


def parse_iw(text):
    """Antenaların ayrıca dəyəri varsa, onların ortasını götürür (daha həssasdır)."""
    m = re.search(r"^\s*signal:\s*(-?\d+)(?:\s*\[([^\]]+)\])?", text, re.M)
    if not m:
        return None
    if m.group(2):
        chains = [int(x) for x in re.findall(r"-?\d+", m.group(2))]
        chains = [c for c in chains if -100 < c < 0]
        if chains:
            return sum(chains) / len(chains)
    return float(m.group(1))


def parse_proc(text, iface):
    for line in text.splitlines():
        if line.strip().startswith(iface + ":"):
            level = float(line.split(":", 1)[1].split()[2])
            return level if level < 0 else None
    return None


def parse_termux(text):
    try:
        value = json.loads(text).get("rssi")
    except (ValueError, AttributeError):
        return None
    # WiFi qoşulu olmayanda Android -127 qaytarır
    return float(value) if isinstance(value, (int, float)) and -100 < value < 0 else None


def read_android():
    try:
        return parse_termux(subprocess.run([TERMUX], capture_output=True, text=True,
                                           stdin=subprocess.DEVNULL, timeout=5).stdout)
    except (OSError, subprocess.TimeoutExpired):
        return None


def read_rssi(iface):
    if shutil.which("iw"):
        try:
            out = subprocess.run(["iw", "dev", iface, "station", "dump"],
                                 capture_output=True, text=True, timeout=2).stdout
            value = parse_iw(out)
            if value is not None:
                return value
        except (OSError, subprocess.TimeoutExpired):
            pass
    try:
        with open("/proc/net/wireless") as f:
            return parse_proc(f.read(), iface)
    except (OSError, ValueError, IndexError):
        return None


def gateway(iface):
    try:
        out = subprocess.run(["ip", "route", "show", "default", "dev", iface],
                             capture_output=True, text=True, timeout=2).stdout
        m = re.search(r"via (\d+\.\d+\.\d+\.\d+)", out)
        return m.group(1) if m else None
    except (OSError, subprocess.TimeoutExpired):
        return None


class Detector:
    def __init__(self, window=WINDOW, calibration=CALIBRATION, hold=HOLD):
        self.window, self.calibration, self.hold = window, calibration, hold
        self.values = deque(maxlen=window)
        self.recalibrate()

    def recalibrate(self):
        self.samples = deque(maxlen=self.calibration)
        self.threshold = None
        self.last_motion = -1e9

    def add(self, rssi, now):
        self.values.append(rssi)
        spread = statistics.pstdev(self.values) if len(self.values) > 1 else 0.0
        if self.threshold is None:
            self.samples.append(spread)
            noisy = False
            if len(self.samples) >= self.calibration:
                # İlk pəncərə dolana qədər olan dəyərlər etibarlı deyil
                quiet = list(self.samples)[self.window:]
                threshold = max(
                    statistics.mean(quiet) + 4 * statistics.pstdev(quiet),
                    statistics.mean(quiet) * 1.6, 0.6)
                # Hədd çox yüksəkdirsə qəbul etmirik: köhnə ölçmələr növbə ilə
                # silinir və son ölçmələr sakit olanda kalibrasiya bitir
                noisy = threshold > MAX_THRESHOLD
                if not noisy:
                    self.threshold = threshold
            return {"state": "calibrating", "level": 0, "noisy": noisy,
                    "progress": round(len(self.samples) / self.calibration, 2)}
        if spread > self.threshold:
            self.last_motion = now
        return {"state": "motion" if now - self.last_motion < self.hold else "still",
                # 50 = hədd, 100 = həddin iki misli və ya çox
                "level": round(min(100, 50 * spread / self.threshold))}


class App:
    def __init__(self, iface, android=False):
        self.iface, self.android = iface, android
        self.hz = ANDROID["hz"] if android else HZ
        self.detector = Detector(ANDROID["window"], ANDROID["calibration"],
                                 ANDROID["hold"]) if android else Detector()
        self.info = {"phone": android, "hz": self.hz,
                     "calibration": round(self.detector.calibration / self.hz)}
        self.lock = threading.Lock()
        self.latest = {"seq": 0, "state": "waiting"}

    def recalibrate(self):
        with self.lock:
            self.detector.recalibrate()

    def run(self):
        seq, due = 0, time.monotonic()
        while True:
            now = time.monotonic()
            rssi = read_android() if self.android else read_rssi(self.iface)
            seq += 1
            with self.lock:
                if rssi is None:
                    result = {"state": "nosignal", "level": 0}
                else:
                    result = self.detector.add(rssi, now)
                    result["rssi"] = round(rssi, 1)
                self.latest = {"seq": seq, "time": time.time(), **self.info, **result}
            due = max(due + 1 / self.hz, time.monotonic())
            time.sleep(max(0, due - time.monotonic()) or 0.001)


PAGE = r"""<!doctype html>
<html lang="az"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>WiFi hərəkət</title>
<style>
:root{--bg:#f3f5f2;--ink:#17231f;--soft:#5d6b65;--line:#cbd4ce;--still:#287a68;--move:#c74716}
@media(prefers-color-scheme:dark){:root{--bg:#111a17;--ink:#e8efeb;--soft:#9aaba3;--line:#33423b;--still:#62bfa8;--move:#ff8a57}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}
main{max-width:880px;margin:auto;padding:24px 18px 40px}
header{display:flex;justify-content:space-between;gap:16px;align-items:flex-start;flex-wrap:wrap}
h1{font-size:34px;line-height:1.15;margin:0}
p{margin:4px 0;color:var(--soft)}
button{font:inherit;color:var(--ink);background:none;border:1px solid var(--soft);border-radius:6px;padding:8px 14px;cursor:pointer}
button:focus-visible{outline:3px solid var(--still);outline-offset:2px}
canvas{display:block;width:100%}
#scene{aspect-ratio:16/10;margin:12px 0;border:1px solid var(--line);border-radius:6px}
#scene.edit{border-color:var(--still);cursor:crosshair;touch-action:none}
#scene.erase{cursor:pointer}
.tools{display:flex;flex-wrap:wrap;gap:8px;margin-top:18px}
button[aria-pressed=true]{background:var(--still);border-color:var(--still);color:var(--bg)}
#tips button{padding:4px 12px;margin-left:8px}
button:disabled{opacity:.45;cursor:default}
#chart{height:130px;border-bottom:1px solid var(--line)}
h2{font-size:17px;margin:26px 0 4px}
ul{list-style:none;padding:0;margin:0}
li{padding:7px 0;border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums}
</style></head><body><main>
<header><div><h1 id="status" role="status">Qoşulur…</h1><p id="detail"></p></div>
<button id="cal">Yenidən kalibrasiya et</button></header>
<div class="tools"><button id="edit" aria-pressed="false">Planı redaktə et</button>
<button id="draw" aria-pressed="true" hidden>Divar çək</button><button id="erase" aria-pressed="false" hidden>Divar sil</button>
<button id="undo" hidden>Geri al</button><button id="clear" hidden>Bütün divarları sil</button></div>
<canvas id="scene" role="img" aria-label="Evin planı: divarlar, router, kompüter və aralarındakı WiFi zonası"></canvas>
<p id="hint"></p>
<div id="survey" hidden><div class="tools"><button id="measure">Burada ölç</button><button id="forget">Ölçmələri sil</button></div><p id="mhint"></p></div>
<ul id="tips" aria-live="polite"></ul>
<h2 id="span">Siqnal gücü, son 30 saniyə</h2>
<canvas id="chart" role="img" aria-label="Siqnal gücü qrafiki"></canvas>
<h2>Son hərəkətlər</h2><ul id="log"><li>Hələ hərəkət qeydə alınmayıb</li></ul>
</main><script>
const $=id=>document.getElementById(id),points=[],events=[];
let phone=false,size=300,need=50;
const dev=(pc,ph)=>phone?ph:pc;
let last={},shown=0,current=null;
const color=n=>getComputedStyle(document.documentElement).getPropertyValue(n).trim();
function ctx(c){const r=devicePixelRatio||1,w=c.clientWidth,h=c.clientHeight;
 if(c.width!==Math.round(w*r)||c.height!==Math.round(h*r)){c.width=Math.round(w*r);c.height=Math.round(h*r)}
 const g=c.getContext('2d');g.setTransform(r,0,0,r,0,0);g.clearRect(0,0,w,h);return[g,w,h]}
function set(id,t){if($(id).textContent!==t)$(id).textContent=t}
function renderLog(){const ul=$('log');ul.replaceChildren();
 for(const e of events.slice(0,12)){const li=document.createElement('li');
  li.textContent=new Date(e.start*1000).toLocaleTimeString('az-AZ',{hour12:false})+' · '+(e.end?Math.max(1,Math.round(e.end-e.start))+' saniyə':'davam edir');ul.append(li)}}
function update(d){const first=!last.state;last=d;
 if(first){phone=!!d.phone;if(d.hz<5){size=120*d.hz;need=15*d.hz;set('span','Siqnal gücü, son 2 dəqiqə')}tools()}sample(d);
 const s=d.state,r=d.rssi===undefined?'':'Siqnal '+d.rssi+' dBm';
 if(s==='calibrating'&&d.noisy){set('status','Kalibrasiya bitmir: siqnal çox dəyişir');set('detail','Təxminən '+d.calibration+' saniyə evdə hərəkət etmə, özü davam edəcək')}
 else if(s==='calibrating'){set('status','Kalibrasiya: '+Math.round(d.progress*100)+'%');set('detail','Bitənə qədər evdə hərəkət etmə')}
 else if(s==='motion'){set('status','Hərəkət var');set('detail',r)}
 else if(s==='still'){set('status','Sakitdir');set('detail',r)}
 else if(s==='nosignal'){set('status','WiFi siqnalı oxunmur');set('detail',dev('Kompüterin','Telefonun')+' WiFi-a qoşulu olduğunu yoxla')}
 if(s==='motion'&&!current){current={start:d.time};events.unshift(current);renderLog()}
 if(s!=='motion'&&current){current.end=d.time;current=null;renderLog()}
 if(d.rssi!==undefined){points.push({v:d.rssi,m:s==='motion'});if(points.length>size)points.shift()}}
// Plan metrlə saxlanır: 16 x 10 m sahə, 0.25 m addım. Yalnız bu brauzerdə qalır.
const PW=16,PH=10,STEP=.25,KEY='wifi-plan';
let plan={walls:[],router:[3,5],pc:[13,5],points:[],no:[]},measuring=null,sugs=[],note='',history=[],editing=false,erasing=false,drag=null,hover=-1;
const point=p=>Array.isArray(p)&&p.length===2&&p.every(Number.isFinite)&&p[0]>=0&&p[0]<=PW&&p[1]>=0&&p[1]<=PH;
try{const p=JSON.parse(localStorage.getItem(KEY));
 if(p&&point(p.router)&&point(p.pc)&&Array.isArray(p.walls))plan={router:p.router,pc:p.pc,
  walls:p.walls.filter(w=>Array.isArray(w)&&w.length===4&&point(w.slice(0,2))&&point(w.slice(2))),
  points:(Array.isArray(p.points)?p.points:[]).filter(q=>Array.isArray(q)&&q.length===4&&point(q.slice(0,2))&&Number.isFinite(q[2])&&q[3]===0),
  no:(Array.isArray(p.no)?p.no:[]).filter(point)}}catch{}
function save(){try{localStorage.setItem(KEY,JSON.stringify(plan))}catch{}}
function remember(){history.push(JSON.stringify(plan));if(history.length>100)history.shift()}
// Divar təklifi. Boş yerdə siqnal məsafə 2 dəfə artanda təxminən 6 dB zəifləyir.
// İki ölçmə arasında bundan JUMP qədər artıq itki varsa, orada maneə ola bilər.
const JUMP=8,CONE=20*Math.PI/180;
function crosses(a,b,[x1,y1,x2,y2]){const o=(p,q,r)=>Math.sign((q[0]-p[0])*(r[1]-p[1])-(q[1]-p[1])*(r[0]-p[0])),c=[x1,y1],d=[x2,y2];
 return o(a,b,c)!==o(a,b,d)&&o(c,d,a)!==o(c,d,b)}
function suggest(plan){const[rx,ry]=plan.router;
 const P=plan.points.map(([x,y,v])=>{const d=Math.hypot(x-rx,y-ry);return{x,y,d,a:Math.atan2(y-ry,x-rx),base:v+20*Math.log10(Math.max(d,.5))}}).sort((a,b)=>a.d-b.d);
 const near=P.filter(p=>p.d>=1&&p.d<=3);if(!near.length)return{ready:false,list:[]};
 const ref=Math.max(...near.map(p=>p.base)),list=[];
 P.forEach((p,i)=>{if(p.d<1||plan.no.some(n=>n[0]===p.x&&n[1]===p.y))return;
  const inner=P.slice(0,i).filter(q=>q.d>=.5&&Math.abs(Math.atan2(Math.sin(q.a-p.a),Math.cos(q.a-p.a)))<CONE).pop();
  const lo=inner?inner.d:.5,extra=(inner?inner.base:ref)-p.base;if(extra<JUMP||p.d-lo<.5)return;
  const ux=Math.cos(p.a),uy=Math.sin(p.a),on=t=>[rx+ux*t,ry+uy*t];
  if(plan.walls.some(w=>crosses(on(lo),on(p.d),w)))return;
  const[cx,cy]=snap(on((lo+p.d)/2)),X=v=>Math.min(PW,Math.max(0,v)),Y=v=>Math.min(PH,Math.max(0,v));
  list.push({p,extra,lo,from:on(lo),to:on(p.d),wall:Math.abs(ux)>Math.abs(uy)?[cx,Y(cy-1),cx,Y(cy+1)]:[X(cx-1),cy,X(cx+1),cy]})});
 return{ready:true,list}}
function survey(){const res=suggest(plan),n=plan.points.length;sugs=res.list;
 $('survey').hidden=!editing;$('measure').disabled=!!measuring;$('forget').disabled=!plan.points.length||!!measuring;
 set('measure',measuring?'Ölçülür: '+Math.round(measuring.v.length/need*100)+'%':'Burada ölç');
 set('mhint',(note?note+' ':'')+(measuring?dev('Laptopu','Telefonu')+' tərpətmə.':!res.ready?'Divar təklifi üçün: routerlə eyni otaqda, 1–3 metr aralıda dur, planda '+dev('kompüteri','telefonu')+' həmin yerə qoy və “Burada ölç” bas.'
  :n<3?'İndi '+dev('laptopu','telefonu')+' başqa otaqlara apar, hər dəfə planda yerini dəyiş və ölç.':sugs.length?'':'Hələ divara oxşar itki görünmür. Daha çox nöqtədə ölç.'));
 $('tips').replaceChildren(...sugs.map((q,i)=>{const li=document.createElement('li');
  li.append((i+1)+'. Burada divar ola bilər: routerdən '+q.lo.toFixed(1)+'–'+q.p.d.toFixed(1)+' m aralıda siqnal gözləniləndən '+Math.round(q.extra)+' dB çox zəifləyir. Səhv ola bilər, özün yoxla.');
  const box=document.createElement('span');box.style.whiteSpace='nowrap';li.append(box);
  for(const[t,yes]of[['Divardır',true],['Deyil',false]]){const b=document.createElement('button');b.textContent=t;b.setAttribute('aria-label',t+', təklif '+(i+1));
   b.onclick=()=>{cancel();remember();if(yes)plan.walls.push(q.wall);else plan.no.push([q.p.x,q.p.y]);save();tools()};box.append(b)}return li}))}
function sample(d){if(!measuring||d.rssi===undefined)return;
 measuring.v.push(d.rssi);
 if(measuring.v.length>=need){const v=measuring.v.sort((a,b)=>a-b),[x,y]=measuring.at;stopMeasure('');remember();
  const same=p=>p[0]===x&&p[1]===y;plan.points=plan.points.filter(p=>!same(p));plan.no=plan.no.filter(p=>!same(p));
  plan.points.push([x,y,(v[need/2-.5|0]+v[need/2|0])/2,0]);save();tools()}else survey()}
function stopMeasure(t){if(measuring)clearTimeout(measuring.timer);measuring=null;note=t}
function tools(){for(const id of['draw','erase','undo','clear'])$(id).hidden=!editing;
 $('edit').textContent=editing?'Hazırdır':'Planı redaktə et';$('edit').setAttribute('aria-pressed',editing);
 $('draw').setAttribute('aria-pressed',!erasing);$('erase').setAttribute('aria-pressed',erasing);
 survey();
 $('undo').disabled=!history.length||!!measuring;$('clear').disabled=!plan.walls.length;
 $('scene').classList.toggle('edit',editing);$('scene').classList.toggle('erase',editing&&erasing);
 set('hint',!editing?'İşıqlı zonanın parlaqlığı ölçülən siqnalın dəyişməsindən gəlir. Proqram hərəkəti tutur, adamın yerini bilmir. Ən çox router ilə '+dev('kompüter','telefon')+' arasındakı işıqlı zonadakı hərəkəti hiss edir.'
  :erasing?'Silmək istədiyin divara kliklə.':'Divar üçün basıb sürüşdür. Routeri və '+dev('kompüteri','telefonu')+' tutub öz yerinə apar. Bir xana 1 metrdir.')}
function at(e){const c=$('scene'),q=c.getBoundingClientRect(),x=(e.clientX-q.left-c.clientLeft)/c.clientWidth*PW,y=(e.clientY-q.top-c.clientTop)/c.clientHeight*PH;
 return[Math.min(PW,Math.max(0,x)),Math.min(PH,Math.max(0,y))]}
const snap=p=>p.map(v=>Math.round(v/STEP)*STEP),reach=()=>16*PW/$('scene').clientWidth;
function wallAt([x,y]){let best=-1,near=reach();plan.walls.forEach(([a,b,c,d],i)=>{
  const u=c-a,v=d-b,t=Math.min(1,Math.max(0,((x-a)*u+(y-b)*v)/(u*u+v*v))),n=Math.hypot(x-a-t*u,y-b-t*v);
  if(n<near){near=n;best=i}});return best}
const sc=$('scene');
sc.onpointerdown=e=>{if(!editing||drag||measuring||e.button)return;const p=at(e);
 if(erasing){const i=wallAt(p);if(i>=0){remember();plan.walls.splice(i,1);hover=-1;save();tools()}return}
 sc.setPointerCapture(e.pointerId);
 const[near,name]=['router','pc'].map(n=>[Math.hypot(p[0]-plan[n][0],p[1]-plan[n][1]),n]).sort((a,b)=>a[0]-b[0])[0];
 drag=near<reach()?{name,id:e.pointerId,before:JSON.stringify(plan)}:{wall:[...snap(p),...snap(p)],id:e.pointerId}};
sc.onpointermove=e=>{if(!editing)return;const p=at(e);
 if(!drag){hover=erasing?wallAt(p):-1;return}
 if(e.pointerId!==drag.id)return;
 if(drag.name)plan[drag.name]=snap(p);else drag.wall.splice(2,2,...snap(p))};
sc.onpointerup=e=>{if(!drag||e.pointerId!==drag.id)return;const d=drag;drag=null;
 if(d.name){if(JSON.stringify(plan)!==d.before){history.push(d.before);note='';
  if(d.name==='router'&&plan.points.length){plan.points=[];plan.no=[];note='Routerin yeri dəyişdi, köhnə ölçmələr silindi.'}}}
 else{const[a,b,c,f]=d.wall;if(a===c&&b===f)return;remember();plan.walls.push(d.wall)}
 save();tools()};
function cancel(){if(drag&&drag.name)plan=JSON.parse(drag.before);drag=null}
sc.onpointercancel=cancel;sc.onpointerleave=()=>{hover=-1};
addEventListener('keydown',e=>{if(e.key==='Escape')cancel()});
$('edit').onclick=()=>{cancel();stopMeasure('');editing=!editing;erasing=false;hover=-1;tools()};
$('draw').onclick=()=>{erasing=false;hover=-1;tools()};$('erase').onclick=()=>{erasing=true;tools()};
$('undo').onclick=()=>{cancel();if(history.length){plan=JSON.parse(history.pop());hover=-1;save();tools()}};
$('clear').onclick=()=>{cancel();remember();plan.walls=[];hover=-1;save();tools()};
$('measure').onclick=()=>{cancel();measuring={at:[...plan.pc],v:[],timer:setTimeout(()=>{stopMeasure('Siqnal gəlmədi, ölçmə alınmadı.');tools()},Math.max(15,45/(last.hz||10))*1000)};note='';tools()};
$('forget').onclick=()=>{cancel();remember();plan.points=[];plan.no=[];note='';save();tools()};
tools();
function scene(){const[g,w,h]=ctx(sc),m=w/PW,move=last.state==='motion',ink=color('--ink');
 shown+=((last.level||0)-shown)*.08;
 if(editing){g.strokeStyle=color('--line');g.lineWidth=1;g.beginPath();
  for(let x=1;x<PW;x++){g.moveTo(x*m,0);g.lineTo(x*m,h)}for(let y=1;y<PH;y++){g.moveTo(0,y*m);g.lineTo(w,y*m)}g.stroke()}
 const c=color(move?'--move':'--still'),R=plan.router.map(v=>v*m),K=plan.pc.map(v=>v*m),dx=K[0]-R[0],dy=K[1]-R[1],len=Math.hypot(dx,dy);
 if(len>1){g.save();g.translate(...R);g.rotate(Math.atan2(dy,dx));
  // Fresnel zonasına bənzər ellips: siqnala ən çox bu sahədəki hərəkət təsir edir
  const B=Math.min(len*.2,80);
  for(let i=4;i>0;i--){g.globalAlpha=.03+shown/900;g.fillStyle=c;g.beginPath();
   g.ellipse(len/2,0,len/2+8,i*B/4,0,0,7);g.fill()}
  g.restore()}
 g.globalAlpha=1;g.lineCap='round';g.lineWidth=Math.max(3,m*.12);
 const line=([a,b,c,d],col)=>{g.strokeStyle=col;g.beginPath();g.moveTo(a*m,b*m);g.lineTo(c*m,d*m);g.stroke()};
 plan.walls.forEach((q,i)=>line(q,i===hover?color('--move'):ink));
 // Təkliflər qırıq xətlə: nazik xətt divarın ola biləcəyi aralıqdır
 for(const q of sugs){g.strokeStyle=color('--move');g.setLineDash([2,6]);g.lineWidth=2;g.beginPath();g.moveTo(...q.from.map(v=>v*m));g.lineTo(...q.to.map(v=>v*m));g.stroke();
  g.setLineDash([m*.25,m*.25]);g.lineWidth=Math.max(3,m*.12);line(q.wall,color('--move'))}
 g.setLineDash([]);
 g.font='14px system-ui,sans-serif';g.textAlign='center';
 const text=(t,x,y)=>{const z=g.measureText(t).width/2+4;x=Math.min(w-z,Math.max(z,x));
  g.lineWidth=4;g.lineJoin='round';g.strokeStyle=color('--bg');g.strokeText(t,x,y);g.fillStyle=ink;g.fillText(t,x,y)};
 for(const[[x,y],label]of[[R,'Router'],[K,dev('Kompüter','Telefon')]]){g.fillStyle=c;g.strokeStyle=color('--bg');g.lineWidth=3;
  g.beginPath();g.arc(x,y,9,0,7);g.stroke();g.fill();text(label,x,y+30>h?y-16:y+27)}
 if(editing)for(const[x,y,v]of plan.points){g.fillStyle=ink;g.beginPath();g.arc(x*m,y*m,4,0,7);g.fill();
  if(x!==plan.pc[0]||y!==plan.pc[1])text(Math.round(v)+'',x*m,y*m+20)}
 sugs.forEach((q,i)=>text((i+1)+'?',(q.wall[0]+q.wall[2])/2*m+16,(q.wall[1]+q.wall[3])/2*m-12));
 if(drag&&drag.wall){const[a,b,c,d]=drag.wall;g.lineWidth=Math.max(3,m*.12);line(drag.wall,color('--still'));
  text(Math.hypot(c-a,d-b).toFixed(2)+' m',(a+c)/2*m,Math.max(16,(b+d)/2*m-12))}}
function chart(){const[g,w,h]=ctx($('chart'));if(points.length<2)return;
 const v=points.map(p=>p.v);let lo=Math.min(...v),hi=Math.max(...v);const mid=(lo+hi)/2,half=Math.max(4,(hi-lo)/2+1);lo=mid-half;hi=mid+half;
 const X=i=>52+(w-52)*(i+size-points.length)/(size-1),Y=q=>h-8-(q-lo)/(hi-lo)*(h-18);
 g.fillStyle=color('--soft');g.font='12px system-ui,sans-serif';g.fillText(hi.toFixed(0)+' dBm',0,14);g.fillText(lo.toFixed(0)+' dBm',0,h-8);
 g.lineWidth=2;for(let i=1;i<points.length;){const k=points[i].m;g.strokeStyle=color(k?'--move':'--still');g.beginPath();g.moveTo(X(i-1),Y(v[i-1]));
  for(;i<points.length&&points[i].m===k;i++)g.lineTo(X(i),Y(v[i]));g.stroke()}}
function frame(){scene();chart();requestAnimationFrame(frame)}frame();
$('cal').onclick=()=>fetch('/calibrate',{method:'POST'});
const es=new EventSource('/events');es.onmessage=e=>update(JSON.parse(e.data));
es.onerror=()=>{set('status','Proqramla əlaqə kəsildi');set('detail','Terminalda proqramın işlədiyini yoxla')};
</script></body></html>"""


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, body=b"", kind="text/plain"):
            self.send_response(code)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/":
                return self.reply(200, PAGE.encode(), "text/html")
            if self.path != "/events":
                return self.reply(404)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            seen = 0
            try:
                while True:
                    data = app.latest
                    if data["seq"] != seen:
                        seen = data["seq"]
                        self.wfile.write(f"data: {json.dumps(data)}\n\n".encode())
                        self.wfile.flush()
                    time.sleep(0.04)
            except OSError:
                pass

        def do_POST(self):
            if self.path != "/calibrate":
                return self.reply(404)
            app.recalibrate()
            self.reply(204)
    return Handler


def stop_on_signals():
    """kill, systemd və ya terminalın bağlanması da Ctrl+C kimi təmiz dayandırsın."""
    for name in ("SIGTERM", "SIGHUP"):
        sig = getattr(signal, name, None)
        # nohup SIGHUP-u söndürür, ona toxunmuruq
        if sig is not None and signal.getsignal(sig) != signal.SIG_IGN:
            signal.signal(sig, lambda *_: sys.exit(0))


def main():
    p = argparse.ArgumentParser(description="WiFi siqnalı ilə təxmini hərəkət göstəricisi")
    p.add_argument("--iface", help="WiFi interfeysi, məsələn wlan0")
    p.add_argument("--port", type=int, default=8765)
    args = p.parse_args()

    iface, ping = args.iface, None
    android = not iface and shutil.which(TERMUX) is not None
    if android:
        print("Android: siqnal yoxlanır...", flush=True)
        if read_android() is None:
            sys.exit("Siqnal oxunmur. WiFi-a qoşul, Termux:API tətbiqini quraşdır və ona icazə ver.")
    else:
        if not iface and os.environ.get("TERMUX_VERSION"):
            sys.exit("Əvvəl bunu işlət: pkg install termux-api (və Termux:API tətbiqini quraşdır)")
        iface = iface or find_interface()
        if not iface:
            sys.exit("WiFi kartı tapılmadı. Bu cihaz ölçə bilməz, WiFi-lı Linux noutbuk və ya Android telefon lazımdır.")
        if read_rssi(iface) is None:
            sys.exit(f"{iface}: siqnal oxunmur. WiFi-a qoşul və lazım olsa: sudo apt install iw")

    stop_on_signals()
    try:
        if not android:
            # Siqnal dəyəri yalnız paket gələndə yenilənir, ona görə routerə ping göndəririk
            gw = gateway(iface)
            if gw and shutil.which("ping"):
                ping = subprocess.Popen(["ping", "-i", "0.2", "-I", iface, gw],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                print("Qeyd: routerə ping göndərilmir, siqnal gec yenilənə bilər.")
            print(f"WiFi interfeysi: {iface}")
        app = App(iface, android)
        server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(app))
        server.daemon_threads = True
        threading.Thread(target=app.run, daemon=True).start()
        print(f"Brauzerdə aç: http://127.0.0.1:{args.port}   (dayandırmaq: Ctrl+C)", flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if ping:
            ping.terminate()


if __name__ == "__main__":
    main()
