"""Andrablicken Scouting Network.

The application supports a local demo mode and a hardened hosted pilot mode.
Match video remains at its authorized external provider; only links are stored.
"""
import os, sqlite3, hashlib, hmac, secrets, json, re, uuid
from pathlib import Path
from datetime import datetime
from urllib.parse import urlsplit
from io import BytesIO
from fastapi import FastAPI, Request, Form, UploadFile, File, HTTPException, BackgroundTasks
from starlette.concurrency import run_in_threadpool
import second_look as ai
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse, FileResponse, JSONResponse, Response
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pdf_reports import render_pdf, render_scout_profile_pdf, PLAYER_FIELDS, OPP_FIELDS, REPORT_SPECS, render_course_certificate_pdf
from academy_db import init_academy, academy_audit

ROOT=Path(__file__).resolve().parent
ENV=os.environ.get('ANDRABLICKEN_ENV','development').strip().lower()
PRODUCTION=ENV=='production'
STORE=Path(os.environ.get('ANDRABLICKEN_STORAGE',str(ROOT/'data')))
STORE.mkdir(parents=True,exist_ok=True)
UPLOADS=STORE/'uploads';UPLOADS.mkdir(exist_ok=True)
CV_UPLOADS=UPLOADS/'cv';CV_UPLOADS.mkdir(exist_ok=True)
DB=STORE/'portal.sqlite3'
SECRET=os.environ.get('ANDRABLICKEN_SESSION_SECRET','').strip()
if not SECRET:
    if PRODUCTION:raise RuntimeError('ANDRABLICKEN_SESSION_SECRET krävs i produktion.')
    secret_path=STORE/'.session_key'
    if not secret_path.exists():secret_path.write_text(secrets.token_hex(32),encoding='ascii')
    SECRET=secret_path.read_text(encoding='ascii').strip()
if len(SECRET)<32:raise RuntimeError('Sessionshemligheten måste vara minst 32 tecken.')
ALLOW_REGISTRATION=os.environ.get('ANDRABLICKEN_ALLOW_REGISTRATION','0' if PRODUCTION else '1')=='1'
SEED_DEMO=os.environ.get('ANDRABLICKEN_SEED_DEMO','0')=='1'
DEMO_PASSWORD=os.environ.get('ANDRABLICKEN_DEMO_PASSWORD','')
MIN_PASSWORD_LENGTH=6
if SEED_DEMO and (PRODUCTION or len(DEMO_PASSWORD)<MIN_PASSWORD_LENGTH):
    raise RuntimeError(f'Demodata får endast aktiveras lokalt med ANDRABLICKEN_DEMO_PASSWORD på minst {MIN_PASSWORD_LENGTH} tecken.')

app=FastAPI(title='Andrablicken Scouting Network')
if PRODUCTION:
    allowed_hosts=[h.strip() for h in os.environ.get('ANDRABLICKEN_ALLOWED_HOSTS','').split(',') if h.strip()]
    if not allowed_hosts:raise RuntimeError('ANDRABLICKEN_ALLOWED_HOSTS krävs i produktion.')
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=allowed_hosts)
app.add_middleware(SessionMiddleware,secret_key=SECRET,https_only=PRODUCTION,same_site='lax',session_cookie='andrablicken_session',max_age=60*60*8)
app.mount('/static',StaticFiles(directory=ROOT/'static'),name='static')
tmpl=Jinja2Templates(directory=str(ROOT/'templates'))
tmpl.env.globals['portal_css_version']=hashlib.sha256((ROOT/'static'/'portal.css').read_bytes()).hexdigest()[:12]
ACADEMY_STATUS_LABELS={
    'draft':'Påbörjad',
    'in_progress':'Pågår',
    'quiz_passed':'Kunskapstest godkänt',
    'submitted':'Inskickad för granskning',
    'changes_requested':'Komplettering behövs',
    'passed':'Godkänd',
    'failed':'Underkänd',
}
tmpl.env.filters['academy_status']=lambda value:ACADEMY_STATUS_LABELS.get(str(value),str(value).replace('_',' ').capitalize())

@app.middleware('http')
async def security_headers(request,call_next):
    response=await call_next(request)
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['X-Frame-Options']='SAMEORIGIN'
    response.headers['Referrer-Policy']='strict-origin-when-cross-origin'
    response.headers['Permissions-Policy']='camera=(), microphone=(), geolocation=()'
    if PRODUCTION:response.headers['Strict-Transport-Security']='max-age=31536000; includeSubDomains'
    return response

TIME_EVIDENCE_FIELDS={'game_context','observations','events','before_substitution','after_substitution','high_press','low_block','transitions_attack','transitions_defense','set_attacking','set_defending','corners','free_kicks'}

def editor_chapters(kind):
    """Build the editor from the exact same headings that drive the PDF."""
    fields=dict(PLAYER_FIELDS if kind=='player' else OPP_FIELDS)
    seen=set();chapters=[]
    for index,(title,questions) in enumerate(REPORT_SPECS[kind]['pages'],start=1):
        rendered=[]
        for question in questions:
            heading,*keys=question
            editable=[];references=[]
            for key in keys:
                if key in seen:references.append(fields.get(key,key))
                else:
                    seen.add(key);editable.append((key,fields.get(key,key)))
            rendered.append({'heading':heading,'fields':editable,'references':references})
        # Include fields reused from earlier chapters when checking empty PDF sections.
        keys_for_page = [key for _, *keys in questions for key in keys]
        chapters.append({'key':f'chapter_{index:02d}','title':title,'questions':rendered,
                         'field_keys':keys_for_page})
    return chapters

def _clamp(value):return max(0,min(1,float(value)))

def normalize_tactics(raw):
    """Validate the compact per-chapter tactical-board payload."""
    try:data=json.loads(raw) if isinstance(raw,str) else raw
    except (ValueError,TypeError):return {}
    if isinstance(data,list):data={'chapter_01':{'markers':data,'arrows':[]}}
    if not isinstance(data,dict):return {}
    clean={}
    for chapter,board in data.items():
        if not re.fullmatch(r'chapter_(0[1-9]|1[0-5])',str(chapter)) or not isinstance(board,dict):continue
        markers=[];team_numbers={'a':set(),'b':set()}
        for marker in board.get('markers',[])[:30] if isinstance(board.get('markers',[]),list) else []:
            try:
                if not isinstance(marker,dict):continue
                team='b' if marker.get('team')=='b' else 'a'
                number=int(marker.get('number',0))
                if number<1 or number>99 or number in team_numbers[team]:
                    number=next((n for n in range(1,100) if n not in team_numbers[team]),1)
                team_numbers[team].add(number)
                markers.append({'x':_clamp(marker['x']),'y':_clamp(marker['y']),'team':team,'number':number})
            except (KeyError,TypeError,ValueError):continue
        arrows=[]
        for arrow in board.get('arrows',[])[:40] if isinstance(board.get('arrows',[]),list) else []:
            try:
                if not isinstance(arrow,dict):continue
                arrows.append({'x1':_clamp(arrow['x1']),'y1':_clamp(arrow['y1']),'x2':_clamp(arrow['x2']),'y2':_clamp(arrow['y2']),'team':'b' if arrow.get('team')=='b' else 'a'})
            except (KeyError,TypeError,ValueError):continue
        if markers or arrows:clean[str(chapter)]={'markers':markers,'arrows':arrows}
    return clean
def db():
    con=sqlite3.connect(DB,timeout=30)
    con.row_factory=sqlite3.Row
    con.execute('PRAGMA foreign_keys=ON')
    con.execute('PRAGMA busy_timeout=30000')
    return con

def password_hash(password):
    salt=os.urandom(16)
    hashed=hashlib.pbkdf2_hmac('sha256',password.encode(),salt,260000)
    return salt.hex()+':'+hashed.hex()

def verify_password(password,stored):
    try:
        salt,h=stored.split(':')
        candidate=hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),260000)
        return hmac.compare_digest(candidate,bytes.fromhex(h))
    except Exception:return False

def normalize_username(value):
    username=(value or '').strip().lower()
    if not re.fullmatch(r'[a-z0-9][a-z0-9._-]{2,31}',username):
        raise ValueError('Användarnamnet ska vara 3–32 tecken och får innehålla a–z, 0–9, punkt, bindestreck och understreck.')
    return username

def init_db():
    with db() as con:
        # SQLite can only switch journal modes before migrations start writing.
        con.execute('PRAGMA journal_mode=WAL').fetchone()
        con.executescript('''
        CREATE TABLE IF NOT EXISTS clubs(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT NOT NULL,username TEXT,email TEXT NOT NULL UNIQUE,password_hash TEXT NOT NULL,role TEXT NOT NULL CHECK(role IN ('admin','scout','club')),club_id INTEGER REFERENCES clubs(id));
        CREATE TABLE IF NOT EXISTS assignments(id INTEGER PRIMARY KEY, club_id INTEGER NOT NULL REFERENCES clubs(id),title TEXT NOT NULL,fixture TEXT NOT NULL,match_date TEXT,deadline TEXT,video_url TEXT,instructions TEXT,scout_id INTEGER REFERENCES users(id),created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS additional_scouts(
            assignment_id INTEGER NOT NULL REFERENCES assignments(id) ON DELETE CASCADE,
            scout_id INTEGER NOT NULL REFERENCES users(id),
            PRIMARY KEY(assignment_id,scout_id)
        );
        CREATE VIEW IF NOT EXISTS assignment_scouts AS
            SELECT id AS assignment_id,scout_id FROM assignments WHERE scout_id IS NOT NULL
            UNION ALL SELECT assignment_id,scout_id FROM additional_scouts;
        CREATE TABLE IF NOT EXISTS applications(id INTEGER PRIMARY KEY,assignment_id INTEGER NOT NULL REFERENCES assignments(id),scout_id INTEGER NOT NULL REFERENCES users(id),created_at TEXT NOT NULL, UNIQUE(assignment_id,scout_id));
        CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY,assignment_id INTEGER NOT NULL REFERENCES assignments(id),scout_id INTEGER NOT NULL REFERENCES users(id),kind TEXT NOT NULL CHECK(kind IN ('player','opposition')),payload TEXT NOT NULL DEFAULT '{}',status TEXT NOT NULL DEFAULT 'draft',review_note TEXT DEFAULT '',created_at TEXT NOT NULL,updated_at TEXT NOT NULL,uploaded_file TEXT);
        CREATE INDEX IF NOT EXISTS reports_by_assignment ON reports(assignment_id,status,scout_id);
        CREATE TABLE IF NOT EXISTS scout_profiles(
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            headline TEXT NOT NULL DEFAULT '', bio TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '',
            years_experience INTEGER NOT NULL DEFAULT 0, experience TEXT NOT NULL DEFAULT '',
            merits TEXT NOT NULL DEFAULT '', competencies TEXT NOT NULL DEFAULT '', languages TEXT NOT NULL DEFAULT '',
            availability TEXT NOT NULL DEFAULT 'open' CHECK(availability IN ('open','limited','unavailable')),
            availability_note TEXT NOT NULL DEFAULT '', cv_file TEXT, cv_original_name TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS lessons(user_id INTEGER NOT NULL REFERENCES users(id),lesson_index INTEGER NOT NULL,done_at TEXT NOT NULL,PRIMARY KEY(user_id,lesson_index));
        CREATE TABLE IF NOT EXISTS quiz_results(user_id INTEGER PRIMARY KEY REFERENCES users(id),best_score INTEGER NOT NULL,passed INTEGER NOT NULL,finished_at TEXT NOT NULL);
        ''')
        user_columns={row['name'] for row in con.execute('PRAGMA table_info(users)').fetchall()}
        if 'username' not in user_columns:
            con.execute('ALTER TABLE users ADD COLUMN username TEXT')
        if 'active' not in user_columns:
            con.execute('ALTER TABLE users ADD COLUMN active INTEGER NOT NULL DEFAULT 1')
        if 'session_version' not in user_columns:
            con.execute('ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 1')
        assignment_columns={row['name'] for row in con.execute('PRAGMA table_info(assignments)').fetchall()}
        if 'scout_request' not in assignment_columns:
            con.execute("ALTER TABLE assignments ADD COLUMN scout_request TEXT NOT NULL DEFAULT ''")
        if 'purpose' not in assignment_columns:
            con.execute("ALTER TABLE assignments ADD COLUMN purpose TEXT NOT NULL DEFAULT 'club'")
        if 'applications_paused' not in assignment_columns:
            con.execute('ALTER TABLE assignments ADD COLUMN applications_paused INTEGER NOT NULL DEFAULT 0')
        if 'public_description' not in assignment_columns:
            con.execute("ALTER TABLE assignments ADD COLUMN public_description TEXT NOT NULL DEFAULT ''")
        report_columns={row['name'] for row in con.execute('PRAGMA table_info(reports)')}
        if 'delivery_note' not in report_columns:
            con.execute("ALTER TABLE reports ADD COLUMN delivery_note TEXT NOT NULL DEFAULT ''")
        init_academy(con)
        ai.init(con)
        used_usernames={row['username'].lower() for row in con.execute("SELECT username FROM users WHERE username IS NOT NULL AND TRIM(username)<>''").fetchall()}
        for existing in con.execute("SELECT id,email FROM users WHERE username IS NULL OR TRIM(username)='' ORDER BY id").fetchall():
            base=re.sub(r'[^a-z0-9._-]+','-',existing['email'].split('@',1)[0].lower()).strip('._-')[:32]
            if len(base)<3:base=f'user{existing["id"]}'
            candidate=base;number=2
            while candidate in used_usernames:
                suffix=f'-{number}';candidate=base[:32-len(suffix)]+suffix;number+=1
            con.execute('UPDATE users SET username=? WHERE id=?',(candidate,existing['id']))
            used_usernames.add(candidate)
        con.execute('CREATE UNIQUE INDEX IF NOT EXISTS users_username_nocase ON users(username COLLATE NOCASE)')
        count=con.execute('SELECT COUNT(*) AS c FROM users').fetchone()['c']
        if not count and SEED_DEMO:
            con.execute('INSERT INTO clubs(name) VALUES (?)',('Demo IF',))
            club_id=con.execute('SELECT id FROM clubs WHERE name=?',('Demo IF',)).fetchone()['id']
            for name,username,email,role,cid in [('Administratör','admin','admin@andrablicken.demo','admin',None),('Demo Scout','scout','scout@andrablicken.demo','scout',None),('Demo Sportchef','klubb','klubb@andrablicken.demo','club',club_id)]:
                con.execute('INSERT INTO users(name,username,email,password_hash,role,club_id) VALUES (?,?,?,?,?,?)',(name,username,email,password_hash(DEMO_PASSWORD),role,cid))
            scout=con.execute("SELECT id FROM users WHERE role='scout'").fetchone()['id']
            now=datetime.now().isoformat(timespec='minutes')
            con.execute('INSERT INTO assignments(club_id,title,fixture,match_date,deadline,video_url,instructions,scout_id,created_at) VALUES (?,?,?,?,?,?,?,?,?)',
                        (club_id,'Pilot: Spelaranalys','Exempellag A – Exempellag B','2026-11-01','2026-11-30','https://www.veo.co/','Bedöm en central mittfältare. Demolänk till leverantörens startsida, inte en verklig match.',scout,now))
            con.execute('INSERT INTO assignments(club_id,title,fixture,match_date,deadline,video_url,instructions,scout_id,created_at) VALUES (?,?,?,?,?,?,?,?,?)',
                        (club_id,'Pilot: Motståndaranalys','Exempellag C – Exempellag D','2026-11-08','2026-11-30','','Analysera press, omställningar och fasta situationer.',None,now))
        elif not count and PRODUCTION:
            email=os.environ.get('ANDRABLICKEN_BOOTSTRAP_ADMIN_EMAIL','').strip().lower()
            username=os.environ.get('ANDRABLICKEN_BOOTSTRAP_ADMIN_USERNAME','').strip().lower()
            password=os.environ.get('ANDRABLICKEN_BOOTSTRAP_ADMIN_PASSWORD','')
            name=os.environ.get('ANDRABLICKEN_BOOTSTRAP_ADMIN_NAME','Administratör').strip()[:120]
            try:username=normalize_username(username)
            except ValueError:username=''
            if not username or not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',email) or len(password)<MIN_PASSWORD_LENGTH:
                raise RuntimeError(f'Giltigt användarnamn, kontakt-e-post och lösenord på minst {MIN_PASSWORD_LENGTH} tecken krävs för en tom produktionsdatabas.')
            con.execute('INSERT INTO users(name,username,email,password_hash,role,club_id) VALUES (?,?,?,?,?,NULL)',
                        (name,username,email,password_hash(password),'admin'))
init_db()

def get_user(request):
    uid=request.session.get('uid')
    if not uid:return None
    with db() as con:user=con.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
    if not user or not user['active'] or request.session.get('sv')!=user['session_version']:
        request.session.clear()
        return None
    return user

def require_user(request,roles=None):
    user=get_user(request)
    if not user:raise HTTPException(401,'Du måste logga in.')
    if roles and user['role'] not in roles:raise HTTPException(403,'Du saknar behörighet.')
    return user

def token(request):
    if 'csrf' not in request.session:request.session['csrf']=secrets.token_urlsafe(32)
    return request.session['csrf']

def check_token(request, value):
    if not value or not hmac.compare_digest(str(value),str(request.session.get('csrf',''))):
        raise HTTPException(403,'Ogiltig formulärtoken. Ladda om sidan.')

def page(request,name,**context):
    return tmpl.TemplateResponse(request,name,{'user':get_user(request),'csrf':token(request),'flash':request.session.pop('flash',None),'allow_registration':ALLOW_REGISTRATION,'seed_demo':SEED_DEMO,'min_password_length':MIN_PASSWORD_LENGTH,**context})

def go(url):return RedirectResponse(url,status_code=303)

def notice(request,message):request.session['flash']=message

# The original column remains the first assignee, including for Academy.
# Scope both the names and the completed report link to the current scout.
ASSIGNMENT_SELECT = '''
    SELECT a.*, c.name AS club_name,
        (SELECT group_concat(u.name, ', ') FROM assignment_scouts m JOIN users u ON u.id=m.scout_id
         WHERE m.assignment_id=a.id AND (:viewer IS NULL OR m.scout_id=:viewer)) AS scout_name,
        EXISTS(SELECT 1 FROM assignment_scouts m WHERE m.assignment_id=a.id AND m.scout_id=:viewer) AS assigned_to_me,
        ar.id AS approved_report_id,ar.updated_at AS completed_at,
        (ar.id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM assignment_scouts m WHERE m.assignment_id=a.id
            AND (:viewer IS NULL OR m.scout_id=:viewer)
            AND NOT EXISTS (SELECT 1 FROM reports r WHERE r.assignment_id=a.id
                AND r.scout_id=m.scout_id AND r.status='approved')
        )) AS completed
    FROM assignments a JOIN clubs c ON c.id=a.club_id
    LEFT JOIN reports ar ON ar.id=(SELECT r.id FROM reports r
        WHERE r.assignment_id=a.id AND r.status='approved' AND (:viewer IS NULL OR r.scout_id=:viewer)
        ORDER BY r.updated_at DESC,r.id DESC LIMIT 1)
'''

def assignment_for(con,aid,user):
    viewer=user['id'] if user['role']=='scout' else None
    return con.execute(ASSIGNMENT_SELECT+' WHERE a.id=:aid',{'aid':aid,'viewer':viewer}).fetchone()

def can_access_assignment(user,a,full=False):
    if user['role']=='admin':return True
    if user['role']=='club':return user['club_id']==a['club_id']
    if a['assigned_to_me']:return True
    return not full and a['purpose']=='club' and a['scout_id'] is None and not a['applications_paused']

def available_scouts(con,aid=None):
    return con.execute('''SELECT u.id,u.name,u.email,ap.id IS NOT NULL AS applied
        FROM users u LEFT JOIN applications ap ON ap.scout_id=u.id AND ap.assignment_id=?
        WHERE u.role='scout' AND u.active=1
        AND NOT EXISTS (SELECT 1 FROM assignment_scouts m WHERE m.assignment_id=? AND m.scout_id=u.id)
        ORDER BY applied DESC,u.name COLLATE NOCASE,u.id''',(aid,aid)).fetchall()

def scout_choices(values):
    ids=[]
    for value in values or []:
        if not value:continue
        if not re.fullmatch(r'[1-9][0-9]{0,17}',value):raise HTTPException(400,'Ogiltigt scoutval.')
        ids.append(int(value))
    return list(dict.fromkeys(ids))

def add_scouts(con,aid,ids):
    # Caller holds the write lock so simultaneous additions never replace each other.
    a=con.execute('SELECT purpose,scout_id FROM assignments WHERE id=?',(aid,)).fetchone()
    if not a:raise HTTPException(404)
    if a['purpose']!='club':raise HTTPException(403,'Examinationer är personliga.')
    assigned={row[0] for row in con.execute('SELECT scout_id FROM assignment_scouts WHERE assignment_id=?',(aid,))}
    new=[sid for sid in ids if sid not in assigned]
    for sid in new:
        if not con.execute("SELECT 1 FROM users WHERE id=? AND role='scout' AND active=1",(sid,)).fetchone():
            raise HTTPException(400,'Välj endast aktiva scouter.')
    count=len(new)
    if new and a['scout_id'] is None:
        con.execute('UPDATE assignments SET scout_id=?,applications_paused=0 WHERE id=?',(new.pop(0),aid))
    con.executemany('INSERT INTO additional_scouts(assignment_id,scout_id) VALUES (?,?)',[(aid,sid) for sid in new])
    return count

def report_row(con,rid):
    return con.execute('''SELECT r.*,a.club_id,a.title AS assignment_title,a.fixture,a.video_url,
        author.name AS author_name,m.scout_id IS NOT NULL AS author_assigned
        FROM reports r JOIN assignments a ON a.id=r.assignment_id JOIN users author ON author.id=r.scout_id
        LEFT JOIN assignment_scouts m ON m.assignment_id=r.assignment_id AND m.scout_id=r.scout_id
        WHERE r.id=?''',(rid,)).fetchone()

def fetch_report(rid):
    with db() as con:return report_row(con,rid)

def lock_editable_report(con,user,rid):
    # Recheck after reading a potentially slow request body, under the same lock as removal.
    con.execute('BEGIN IMMEDIATE')
    report=report_row(con,rid)
    if not report:raise HTTPException(404)
    if not can_view_report(user,report):raise HTTPException(403)
    if report['status'] not in ('draft','changes_requested'):raise HTTPException(409,'Rapporten är låst.')
    return report

def can_view_scout_profile(user,scout_id):
    if user['role']=='admin' or (user['role']=='scout' and user['id']==scout_id):return True
    if user['role']!='club':return False
    with db() as con:
        return con.execute('''SELECT 1 FROM assignments a
            LEFT JOIN applications ap ON ap.assignment_id=a.id AND ap.scout_id=?
            LEFT JOIN reports r ON r.assignment_id=a.id AND r.scout_id=? AND r.status='approved'
            WHERE a.club_id=? AND a.purpose='club' AND (EXISTS (
                SELECT 1 FROM assignment_scouts m WHERE m.assignment_id=a.id AND m.scout_id=?
            ) OR ap.id IS NOT NULL OR r.id IS NOT NULL) LIMIT 1''',
            (scout_id,scout_id,user['club_id'],scout_id)).fetchone() is not None

def scout_profile_data(scout_id,club_id=None):
    with db() as con:
        scout=con.execute("SELECT id,name,username,email FROM users WHERE id=? AND role='scout' AND active=1",(scout_id,)).fetchone()
        if not scout:return None,None,[],[]
        profile=con.execute('SELECT * FROM scout_profiles WHERE user_id=?',(scout_id,)).fetchone()
        club_filter=' AND a.club_id=?' if club_id is not None else ''
        params=(scout_id,club_id) if club_id is not None else (scout_id,)
        verified_reports=con.execute('''SELECT r.id,r.kind,r.updated_at,a.id AS assignment_id,a.title,a.fixture,a.match_date,c.name AS club_name,
                EXISTS(SELECT 1 FROM assignment_scouts m WHERE m.assignment_id=a.id AND m.scout_id=r.scout_id) AS author_assigned
            FROM reports r JOIN assignments a ON a.id=r.assignment_id JOIN clubs c ON c.id=a.club_id
            WHERE r.scout_id=? AND r.status='approved' AND a.purpose='club' '''+club_filter+' ORDER BY r.updated_at DESC,r.id DESC',params).fetchall()
        verified_assignments=con.execute('''SELECT a.id,a.title,a.fixture,a.match_date,c.name AS club_name,MAX(r.updated_at) AS verified_at,COUNT(r.id) AS report_count
            FROM assignments a JOIN clubs c ON c.id=a.club_id JOIN reports r ON r.assignment_id=a.id
            WHERE r.scout_id=? AND r.status='approved' AND a.purpose='club' '''+club_filter+'''
            GROUP BY a.id,a.title,a.fixture,a.match_date,c.name ORDER BY verified_at DESC,a.id DESC''',params).fetchall()
    return scout,profile,verified_assignments,verified_reports

def profile_lines(value):
    return [part.strip() for part in re.split(r'[\n,;]+',value or '') if part.strip()][:40]

def can_view_report(user,r):
    if user['role']=='admin':return True
    if user['role']=='scout':return r['scout_id']==user['id'] and r['author_assigned']
    return user['role']=='club' and user['club_id']==r['club_id'] and r['status']=='approved'

def safe_video_url(value):
    value=(value or '').strip()
    if not value:return ''
    try:
        parts=urlsplit(value)
        if parts.scheme not in ('https','http') or not parts.netloc or parts.username:return ''
        return value
    except Exception:return ''

@app.get('/',response_class=HTMLResponse)
def landing():return FileResponse(ROOT/'static'/'index.html')

@app.api_route('/favicon.ico',methods=['GET','HEAD'],include_in_schema=False)
def favicon():
    return FileResponse(ROOT/'static'/'favicon.ico',media_type='image/x-icon')

@app.get('/login',response_class=HTMLResponse)
def login_page(request:Request):return page(request,'login.html')

@app.post('/login')
async def login(request:Request,username:str=Form(...),password:str=Form(...),csrf:str=Form(...)):
    check_token(request,csrf)
    with db() as con:u=con.execute('SELECT * FROM users WHERE username=? COLLATE NOCASE',(username.strip(),)).fetchone()
    if not u or not verify_password(password,u['password_hash']):
        return page(request,'login.html',error='Fel användarnamn eller lösenord.')
    if not u['active']:
        return page(request,'login.html',error='Kontot är avstängt. Kontakta administratören.')
    request.session.clear();request.session['uid']=u['id'];request.session['sv']=u['session_version'];request.session['csrf']=secrets.token_urlsafe(32)
    return go('/app')

@app.get('/register',response_class=HTMLResponse)
def register_page(request:Request):
    if not ALLOW_REGISTRATION:raise HTTPException(404)
    return page(request,'register.html')

@app.post('/register')
async def register(request:Request,name:str=Form(...),username:str=Form(...),email:str=Form(...),password:str=Form(...),role:str=Form(...),club_name:str=Form(''),csrf:str=Form(...)):
    if not ALLOW_REGISTRATION:raise HTTPException(404)
    check_token(request,csrf)
    name=name.strip()[:120];email=email.strip().lower()[:254]
    try:username=normalize_username(username)
    except ValueError as exc:return page(request,'register.html',error=str(exc))
    if role not in ['club','scout'] or not name or not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',email) or len(password)<MIN_PASSWORD_LENGTH:
        return page(request,'register.html',error=f'Ange korrekt namn, kontakt-e-post och lösenord (minst {MIN_PASSWORD_LENGTH} tecken).')
    if role=='club' and not club_name.strip():return page(request,'register.html',error='Ange klubbnamn.')
    try:
        with db() as con:
            club_id=None
            if role=='club':
                existing=con.execute('SELECT id FROM clubs WHERE name=?',(club_name.strip(),)).fetchone()
                if existing:return page(request,'register.html',error='Klubbnamnet finns redan i pilotportalen. Kontakta administratören.')
                con.execute('INSERT INTO clubs(name) VALUES (?)',(club_name.strip()[:120],))
                club_id=con.execute('SELECT last_insert_rowid() AS id').fetchone()['id']
            con.execute('INSERT INTO users(name,username,email,password_hash,role,club_id) VALUES (?,?,?,?,?,?)',(name,username,email,password_hash(password),role,club_id))
            uid=con.execute('SELECT last_insert_rowid() AS id').fetchone()['id']
    except sqlite3.IntegrityError:return page(request,'register.html',error='Användarnamnet eller e-postadressen används redan.')
    request.session.clear();request.session['uid']=uid;request.session['sv']=1;request.session['csrf']=secrets.token_urlsafe(32)
    return go('/app')

@app.post('/logout')
async def logout(request:Request,csrf:str=Form(...)):
    check_token(request,csrf);request.session.clear();return go('/')

@app.get('/mallbibliotek',response_class=HTMLResponse)
def template_library(request:Request):
    u=require_user(request)
    with db() as con:
        query='''SELECT r.id,r.kind,r.status,r.uploaded_file,a.title AS assignment_title,
                 a.fixture,c.name AS club_name
                 FROM reports r
                 JOIN assignments a ON a.id=r.assignment_id
                 JOIN clubs c ON c.id=a.club_id
                 WHERE r.status IN ('draft','changes_requested')'''
        if u['role']=='admin':
            editable_reports=con.execute(query+' ORDER BY r.updated_at DESC').fetchall()
        elif u['role']=='scout':
            editable_reports=con.execute(query+''' AND r.scout_id=? AND EXISTS (
                SELECT 1 FROM assignment_scouts m WHERE m.assignment_id=r.assignment_id AND m.scout_id=r.scout_id)
                ORDER BY r.updated_at DESC''',(u['id'],)).fetchall()
        else:
            editable_reports=[]
    return page(request,'template_library.html',editable_reports=editable_reports)

@app.get('/account',response_class=HTMLResponse)
def account_page(request:Request):
    require_user(request)
    return page(request,'account.html')

@app.get('/scouts/me')
def my_scout_profile(request:Request):
    user=require_user(request,('scout',))
    return go(f'/scouts/{user["id"]}')

@app.get('/scouts/{scout_id}',response_class=HTMLResponse)
def scout_profile(request:Request,scout_id:int):
    user=require_user(request)
    scout,profile,verified_assignments,verified_reports=scout_profile_data(scout_id,user['club_id'] if user['role']=='club' else None)
    if not scout:raise HTTPException(404)
    if not can_view_scout_profile(user,scout_id):raise HTTPException(403)
    return page(request,'scout_profile.html',scout=scout,profile=profile,
        verified_assignments=verified_assignments,verified_reports=verified_reports,
        competencies=profile_lines(profile['competencies'] if profile else ''),
        languages=profile_lines(profile['languages'] if profile else ''),
        can_edit=user['role']=='scout' and user['id']==scout_id)

@app.post('/scouts/{scout_id}')
async def update_scout_profile(request:Request,scout_id:int,headline:str=Form(''),bio:str=Form(''),location:str=Form(''),years_experience:int=Form(0),experience:str=Form(''),merits:str=Form(''),competencies:str=Form(''),languages:str=Form(''),availability:str=Form('open'),availability_note:str=Form(''),csrf:str=Form(...)):
    user=require_user(request,('scout',));check_token(request,csrf)
    if user['id']!=scout_id:raise HTTPException(403)
    if availability not in ('open','limited','unavailable'):raise HTTPException(400,'Ogiltig tillgänglighet.')
    years=max(0,min(80,years_experience))
    now=datetime.now().isoformat(timespec='minutes')
    with db() as con:
        con.execute('''INSERT INTO scout_profiles(user_id,headline,bio,location,years_experience,experience,merits,competencies,languages,availability,availability_note,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET headline=excluded.headline,bio=excluded.bio,location=excluded.location,
            years_experience=excluded.years_experience,experience=excluded.experience,merits=excluded.merits,
            competencies=excluded.competencies,languages=excluded.languages,availability=excluded.availability,
            availability_note=excluded.availability_note,updated_at=excluded.updated_at''',
            (scout_id,headline.strip()[:160],bio.strip()[:5000],location.strip()[:160],years,
             experience.strip()[:10000],merits.strip()[:10000],competencies.strip()[:3000],languages.strip()[:3000],
             availability,availability_note.strip()[:1000],now))
    notice(request,'Scoutprofilen har uppdaterats.')
    return go(f'/scouts/{scout_id}')

@app.post('/scouts/{scout_id}/cv')
async def upload_scout_cv(request:Request,scout_id:int,file:UploadFile=File(...),csrf:str=Form(...)):
    user=require_user(request,('scout',));check_token(request,csrf)
    if user['id']!=scout_id:raise HTTPException(403)
    if not file.filename or not file.filename.lower().endswith('.pdf'):raise HTTPException(400,'CV måste vara en PDF.')
    content=await file.read(8*1024*1024+1)
    if len(content)>8*1024*1024 or not content.startswith(b'%PDF-'):
        raise HTTPException(400,'CV måste vara en PDF på högst 8 MB.')
    fname=uuid.uuid4().hex+'.pdf';now=datetime.now().isoformat(timespec='minutes')
    (CV_UPLOADS/fname).write_bytes(content)
    with db() as con:
        old=con.execute('SELECT cv_file FROM scout_profiles WHERE user_id=?',(scout_id,)).fetchone()
        con.execute('''INSERT INTO scout_profiles(user_id,cv_file,cv_original_name,updated_at) VALUES (?,?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET cv_file=excluded.cv_file,cv_original_name=excluded.cv_original_name,updated_at=excluded.updated_at''',
            (scout_id,fname,Path(file.filename).name[:180],now))
    if old and old['cv_file']:
        try:(CV_UPLOADS/Path(old['cv_file']).name).unlink(missing_ok=True)
        except OSError:pass
    notice(request,'Ditt CV har laddats upp.')
    return go(f'/scouts/{scout_id}')

@app.get('/scouts/{scout_id}/cv')
def download_scout_cv(request:Request,scout_id:int):
    user=require_user(request)
    if not can_view_scout_profile(user,scout_id):raise HTTPException(403)
    scout,profile,_,_=scout_profile_data(scout_id,user['club_id'] if user['role']=='club' else None)
    if not scout or not profile or not profile['cv_file']:raise HTTPException(404)
    path=CV_UPLOADS/Path(profile['cv_file']).name
    if not path.exists():raise HTTPException(404)
    return FileResponse(path,media_type='application/pdf',filename=f'cv-{scout["username"]}.pdf',headers={'Cache-Control':'private, no-store'})

@app.get('/scouts/{scout_id}/pdf')
def scout_profile_pdf(request:Request,scout_id:int):
    user=require_user(request)
    if not can_view_scout_profile(user,scout_id):raise HTTPException(403)
    scout,profile,verified_assignments,verified_reports=scout_profile_data(scout_id,user['club_id'] if user['role']=='club' else None)
    if not scout:raise HTTPException(404)
    data=dict(profile) if profile else {}
    data.update({'name':scout['name'],'username':scout['username'],'email':scout['email']})
    body=render_scout_profile_pdf(data,[dict(row) for row in verified_assignments],[dict(row) for row in verified_reports])
    return StreamingResponse(BytesIO(body),media_type='application/pdf',headers={
        'Content-Disposition':f'attachment; filename="andrablicken-scoutprofil-{scout["username"]}.pdf"',
        'Cache-Control':'private, no-store'})

@app.post('/account/password')
async def change_password(request:Request,current_password:str=Form(...),new_password:str=Form(...),confirm_password:str=Form(...),csrf:str=Form(...)):
    user=require_user(request);check_token(request,csrf)
    if new_password!=confirm_password:
        return page(request,'account.html',error='De nya lösenorden matchar inte.')
    if len(new_password)<MIN_PASSWORD_LENGTH:
        return page(request,'account.html',error=f'Det nya lösenordet måste vara minst {MIN_PASSWORD_LENGTH} tecken.')
    if not verify_password(current_password,user['password_hash']):
        return page(request,'account.html',error='Nuvarande lösenord är fel.')
    with db() as con:
        con.execute('UPDATE users SET password_hash=?,session_version=session_version+1 WHERE id=?',(password_hash(new_password),user['id']))
        session_version=con.execute('SELECT session_version FROM users WHERE id=?',(user['id'],)).fetchone()['session_version']
    request.session['sv']=session_version
    notice(request,'Lösenordet har ändrats. Andra inloggade sessioner har avslutats.')
    return go('/account')

def admin_form_values(name,username,email,role,club_id):
    name=name.strip()[:120]
    username=normalize_username(username)
    email=email.strip().lower()[:254]
    if not name or not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',email):
        raise ValueError('Ange ett namn och en giltig e-postadress.')
    if role not in ('admin','scout','club'):
        raise ValueError('Ogiltig roll.')
    selected_club=int(club_id) if role=='club' and str(club_id).isdigit() else None
    if role=='club' and selected_club is None:
        raise ValueError('Ett klubbkonto måste kopplas till en klubb.')
    return name,username,email,role,selected_club

@app.get('/admin/users',response_class=HTMLResponse)
def admin_users_page(request:Request):
    require_user(request,('admin',))
    with db() as con:
        clubs=con.execute('''SELECT c.*,
            (SELECT COUNT(*) FROM users u WHERE u.club_id=c.id) AS user_count,
            (SELECT COUNT(*) FROM users u WHERE u.club_id=c.id AND u.active=1) AS active_user_count,
            (SELECT COUNT(*) FROM assignments a WHERE a.club_id=c.id AND a.purpose='club') AS assignment_count
            FROM clubs c ORDER BY c.name='Andrablicken Academy',c.name''').fetchall()
        assignable_clubs=[club for club in clubs if club['name']!='Andrablicken Academy']
        users=con.execute('SELECT u.*,c.name AS club_name FROM users u LEFT JOIN clubs c ON c.id=u.club_id ORDER BY u.active DESC,u.name').fetchall()
    return page(request,'admin_users.html',clubs=clubs,assignable_clubs=assignable_clubs,users=users)

@app.post('/admin/clubs')
async def admin_create_club(request:Request,name:str=Form(...),csrf:str=Form(...)):
    require_user(request,('admin',));check_token(request,csrf)
    name=name.strip()[:120]
    if not name:raise HTTPException(400,'Klubbnamn krävs.')
    if name.casefold()=='andrablicken academy'.casefold():
        notice(request,'Det klubbnamnet är reserverat för Academy-examinationer.')
        return go('/admin/users')
    try:
        with db() as con:
            if con.execute('SELECT 1 FROM clubs WHERE name=? COLLATE NOCASE',(name,)).fetchone():
                raise sqlite3.IntegrityError
            con.execute('INSERT INTO clubs(name) VALUES (?)',(name,))
    except sqlite3.IntegrityError:
        notice(request,'Klubbnamnet finns redan.')
        return go('/admin/users')
    notice(request,f'Klubben {name} har skapats.')
    return go('/admin/users')

@app.post('/admin/clubs/{club_id}/update')
async def admin_update_club(request:Request,club_id:int,name:str=Form(...),csrf:str=Form(...)):
    require_user(request,('admin',));check_token(request,csrf)
    name=name.strip()[:120]
    if not name:
        notice(request,'Klubbnamn krävs.');return go('/admin/users')
    with db() as con:
        club=con.execute('SELECT * FROM clubs WHERE id=?',(club_id,)).fetchone()
        if not club:raise HTTPException(404)
        if club['name']=='Andrablicken Academy':
            notice(request,'Academy-klubben är en skyddad systemkoppling och kan inte redigeras.')
            return go('/admin/users')
        duplicate=con.execute('SELECT 1 FROM clubs WHERE id<>? AND name=? COLLATE NOCASE',(club_id,name)).fetchone()
        if duplicate:
            notice(request,'Klubbnamnet finns redan.');return go('/admin/users')
        try:con.execute('UPDATE clubs SET name=? WHERE id=?',(name,club_id))
        except sqlite3.IntegrityError:
            notice(request,'Klubbnamnet finns redan.');return go('/admin/users')
    notice(request,f'Klubben har bytt namn till {name}. Kopplade konton och uppdrag är kvar.')
    return go(f'/admin/users#club-{club_id}')

@app.post('/admin/users')
async def admin_create_user(request:Request,name:str=Form(...),username:str=Form(...),email:str=Form(...),role:str=Form(...),club_id:str=Form(''),password:str=Form(...),confirm_password:str=Form(...),csrf:str=Form(...)):
    require_user(request,('admin',));check_token(request,csrf)
    try:name,username,email,role,selected_club=admin_form_values(name,username,email,role,club_id)
    except ValueError as exc:
        notice(request,str(exc));return go('/admin/users')
    if password!=confirm_password or len(password)<MIN_PASSWORD_LENGTH:
        notice(request,f'Lösenorden måste matcha och vara minst {MIN_PASSWORD_LENGTH} tecken.')
        return go('/admin/users')
    try:
        with db() as con:
            if selected_club:
                club=con.execute('SELECT name FROM clubs WHERE id=?',(selected_club,)).fetchone()
                if not club:raise ValueError('Klubben finns inte.')
                if club['name']=='Andrablicken Academy':raise ValueError('Academy-klubben kan inte kopplas till användarkonton.')
            con.execute('INSERT INTO users(name,username,email,password_hash,role,club_id,active,session_version) VALUES (?,?,?,?,?,?,1,1)',(name,username,email,password_hash(password),role,selected_club))
    except sqlite3.IntegrityError:
        notice(request,'Användarnamnet eller e-postadressen används redan.')
        return go('/admin/users')
    except ValueError as exc:
        notice(request,str(exc));return go('/admin/users')
    notice(request,f'Kontot för {name} har skapats.')
    return go('/admin/users')

@app.post('/admin/users/{user_id}/update')
async def admin_update_user(request:Request,user_id:int,name:str=Form(...),username:str=Form(...),email:str=Form(...),role:str=Form(...),club_id:str=Form(''),csrf:str=Form(...)):
    admin=require_user(request,('admin',));check_token(request,csrf)
    try:name,username,email,role,selected_club=admin_form_values(name,username,email,role,club_id)
    except ValueError as exc:
        notice(request,str(exc));return go('/admin/users')
    with db() as con:
        target=con.execute('SELECT * FROM users WHERE id=?',(user_id,)).fetchone()
        if not target:raise HTTPException(404)
        if selected_club:
            club=con.execute('SELECT name FROM clubs WHERE id=?',(selected_club,)).fetchone()
            if not club:
                notice(request,'Klubben finns inte.');return go('/admin/users')
            if club['name']=='Andrablicken Academy':
                notice(request,'Academy-klubben kan inte kopplas till användarkonton.');return go('/admin/users')
        active_admins=con.execute("SELECT COUNT(*) AS c FROM users WHERE role='admin' AND active=1").fetchone()['c']
        if target['role']=='admin' and target['active'] and role!='admin' and active_admins<=1:
            notice(request,'Den sista aktiva administratören kan inte byta roll.');return go('/admin/users')
        if user_id==admin['id'] and role!='admin':
            notice(request,'Du kan inte ta bort din egen administratörsroll.');return go('/admin/users')
        try:
            con.execute('UPDATE users SET name=?,username=?,email=?,role=?,club_id=?,session_version=session_version+1 WHERE id=?',(name,username,email,role,selected_club,user_id))
        except sqlite3.IntegrityError:
            notice(request,'Användarnamnet eller e-postadressen används redan.');return go('/admin/users')
        new_version=con.execute('SELECT session_version FROM users WHERE id=?',(user_id,)).fetchone()['session_version']
    if user_id==admin['id']:request.session['sv']=new_version
    notice(request,f'Kontot för {name} har uppdaterats.')
    return go('/admin/users')

@app.post('/admin/users/{user_id}/status')
async def admin_user_status(request:Request,user_id:int,action:str=Form(...),csrf:str=Form(...)):
    admin=require_user(request,('admin',));check_token(request,csrf)
    active=1 if action=='activate' else 0 if action=='deactivate' else None
    if active is None:raise HTTPException(400)
    if user_id==admin['id'] and not active:
        notice(request,'Du kan inte stänga av ditt eget konto.');return go('/admin/users')
    with db() as con:
        target=con.execute('SELECT * FROM users WHERE id=?',(user_id,)).fetchone()
        if not target:raise HTTPException(404)
        active_admins=con.execute("SELECT COUNT(*) AS c FROM users WHERE role='admin' AND active=1").fetchone()['c']
        if not active and target['role']=='admin' and target['active'] and active_admins<=1:
            notice(request,'Den sista aktiva administratören kan inte stängas av.');return go('/admin/users')
        con.execute('UPDATE users SET active=?,session_version=session_version+1 WHERE id=?',(active,user_id))
    notice(request,'Kontot har aktiverats.' if active else 'Kontot har stängts av och dess sessioner har avslutats.')
    return go('/admin/users')

@app.post('/admin/users/{user_id}/password')
async def admin_reset_password(request:Request,user_id:int,password:str=Form(...),confirm_password:str=Form(...),csrf:str=Form(...)):
    admin=require_user(request,('admin',));check_token(request,csrf)
    if password!=confirm_password or len(password)<MIN_PASSWORD_LENGTH:
        notice(request,f'Lösenorden måste matcha och vara minst {MIN_PASSWORD_LENGTH} tecken.');return go('/admin/users')
    with db() as con:
        target=con.execute('SELECT name FROM users WHERE id=?',(user_id,)).fetchone()
        if not target:raise HTTPException(404)
        con.execute('UPDATE users SET password_hash=?,session_version=session_version+1 WHERE id=?',(password_hash(password),user_id))
        new_version=con.execute('SELECT session_version FROM users WHERE id=?',(user_id,)).fetchone()['session_version']
    if user_id==admin['id']:request.session['sv']=new_version
    notice(request,f'Lösenordet för {target["name"]} har återställts och gamla sessioner har avslutats.')
    return go('/admin/users')

@app.get('/app',response_class=HTMLResponse)
def dashboard(request:Request):
    u=require_user(request)
    admin_applications=[]
    academy_exam_count=0
    query=ASSIGNMENT_SELECT+" WHERE a.purpose='club' "
    params={'viewer':None}
    if u['role']=='club':
        query+='AND a.club_id=:club '
        params['club']=u['club_id']
    elif u['role']=='scout':
        query+='AND ((a.scout_id IS NULL AND a.applications_paused=0) OR assigned_to_me) '
        params['viewer']=u['id']
    with db() as con:
        assignments=con.execute(query+'ORDER BY a.id DESC',params).fetchall()
        if u['role']=='admin':
            reports=con.execute("SELECT r.*,a.title AS assignment_title,c.name AS club_name,author.name AS author_name FROM reports r JOIN users author ON author.id=r.scout_id JOIN assignments a ON a.id=r.assignment_id JOIN clubs c ON c.id=a.club_id WHERE a.purpose='club' ORDER BY r.id DESC LIMIT 12").fetchall()
            admin_applications=con.execute('''SELECT ap.id,ap.assignment_id,ap.scout_id,ap.created_at,
                a.title,a.fixture,c.name AS club_name,u.name AS scout_name,u.email AS scout_email
                FROM applications ap JOIN assignments a ON a.id=ap.assignment_id
                JOIN clubs c ON c.id=a.club_id JOIN users u ON u.id=ap.scout_id
                WHERE a.purpose='club' AND a.scout_id IS NULL AND a.applications_paused=0 AND u.role='scout' AND u.active=1 ORDER BY ap.created_at DESC''').fetchall()
            academy_exam_count=con.execute("SELECT COUNT(*) AS c FROM academy_examinations WHERE status='submitted'").fetchone()['c']
        elif u['role']=='club':
            reports=con.execute("SELECT r.*,a.title AS assignment_title,c.name AS club_name,author.name AS author_name FROM reports r JOIN users author ON author.id=r.scout_id JOIN assignments a ON a.id=r.assignment_id JOIN clubs c ON c.id=a.club_id WHERE a.club_id=? AND a.purpose='club' AND r.status=? ORDER BY r.id DESC",(u['club_id'],'approved')).fetchall()
        else:
            reports=con.execute("SELECT r.*,a.title AS assignment_title,c.name AS club_name,author.name AS author_name FROM reports r JOIN users author ON author.id=r.scout_id JOIN assignments a ON a.id=r.assignment_id JOIN clubs c ON c.id=a.club_id JOIN assignment_scouts m ON m.assignment_id=a.id AND m.scout_id=r.scout_id WHERE r.scout_id=? AND a.purpose='club' ORDER BY r.id DESC",(u['id'],)).fetchall()
    completed_assignments=[a for a in assignments if a['completed']]
    completed_assignments.sort(key=lambda a:(a['completed_at'] or '',a['id']),reverse=True)
    active_assignments=[a for a in assignments if not a['completed']]
    return page(request,'dashboard.html',active_assignments=active_assignments,completed_assignments=completed_assignments,reports=reports,admin_applications=admin_applications,academy_exam_count=academy_exam_count)

@app.get('/assignments/new',response_class=HTMLResponse)
def new_assignment_page(request:Request):
    u=require_user(request,('admin','club'))
    with db() as con:
        clubs=con.execute("SELECT * FROM clubs WHERE name<>'Andrablicken Academy' ORDER BY name").fetchall() if u['role']=='admin' else con.execute('SELECT * FROM clubs WHERE id=?',(u['club_id'],)).fetchall()
        scouts=available_scouts(con) if u['role']=='admin' else []
    return page(request,'new_assignment.html',clubs=clubs,scouts=scouts)

@app.post('/assignments/new')
async def new_assignment(request:Request,club_id:int=Form(...),title:str=Form(...),fixture:str=Form(...),match_date:str=Form(''),deadline:str=Form(''),video_url:str=Form(''),instructions:str=Form(''),public_description:str=Form(''),scout_request:str=Form(''),scout_id:list[str]|None=Form(None),csrf:str=Form(...)):
    u=require_user(request,('admin','club'));check_token(request,csrf)
    if u['role']=='club' and u['club_id']!=club_id:raise HTTPException(403)
    if not title.strip() or not fixture.strip():raise HTTPException(400,'Titel och match krävs.')
    video=safe_video_url(video_url)
    if video_url.strip() and not video:raise HTTPException(400,'Videolänken måste börja med https:// eller http://')
    ids=scout_choices(scout_id) if u['role']=='admin' else []
    with db() as con:
        target_club=con.execute('SELECT name FROM clubs WHERE id=?',(club_id,)).fetchone()
        if not target_club:raise HTTPException(404)
        if target_club['name']=='Andrablicken Academy':raise HTTPException(400,'Academy-klubben är reserverad för examinationer.')
        con.execute('INSERT INTO assignments(club_id,title,fixture,match_date,deadline,video_url,instructions,public_description,scout_request,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (club_id,title.strip()[:160],fixture.strip()[:160],match_date[:20],deadline[:20],video,instructions[:5000],public_description.strip()[:500],scout_request.strip()[:2000],datetime.now().isoformat(timespec='minutes')))
        aid=con.execute('SELECT last_insert_rowid() AS id').fetchone()['id']
        if ids:add_scouts(con,aid,ids)
    notice(request,'Uppdraget är skapat.')
    return go(f'/assignments/{aid}')

def report_comparisons(reports):
    groups=[]
    for kind,fields,label in [('player',PLAYER_FIELDS,'spelarrapporter'),('opposition',OPP_FIELDS,'motståndarrapporter')]:
        columns=[r for r in reports if r['kind']==kind]
        if len(columns)<2:continue
        payloads=[json.loads(r['payload']) for r in columns]
        rows=[]
        for key,title in fields:
            if key in ('scout_name','source','tactics'):continue
            values=[payload.get(key,'') for payload in payloads]
            if any(values):rows.append((title,values))
        groups.append({'label':label,'columns':columns,'rows':rows})
    return groups

@app.get('/assignments/{aid}',response_class=HTMLResponse)
def assignment_detail(request:Request,aid:int):
    u=require_user(request)
    with db() as con:
        con.execute('BEGIN')
        a=assignment_for(con,aid,u)
        if not a:raise HTTPException(404)
        if not can_access_assignment(u,a):raise HTTPException(403)
        full=can_access_assignment(u,a,full=True)
        query='''SELECT r.*,u.name AS scout_name FROM reports r JOIN users u ON u.id=r.scout_id
                 WHERE r.assignment_id=:aid'''
        if u['role']=='club':query+=" AND r.status='approved'"
        elif u['role']=='scout':
            query+=' AND r.scout_id=:uid' if full else ' AND 0'
        reports=con.execute(query+' ORDER BY r.id DESC',{'aid':aid,'uid':u['id']}).fetchall()
        members=[]
        if u['role'] in ('admin','club'):
            members=con.execute('''SELECT u.id,u.name,u.username FROM assignment_scouts m JOIN users u ON u.id=m.scout_id
                WHERE m.assignment_id=? ORDER BY u.name COLLATE NOCASE,u.id''',(aid,)).fetchall()
        manage=u['role']=='admin' and a['purpose']=='club'
        scouts=available_scouts(con,aid) if manage else []
        has_applied=u['role']=='scout' and con.execute('SELECT 1 FROM applications WHERE assignment_id=? AND scout_id=?',(aid,u['id'])).fetchone() is not None
    return page(request,'assignment.html',a=a,reports=reports,scouts=scouts,members=members,
        comparisons=report_comparisons(reports) if manage else [],manage=manage,
        has_applied=has_applied,full=full,completed=a['purpose']=='club' and a['completed'])

@app.post('/assignments/{aid}/apply')
async def apply(request:Request,aid:int,csrf:str=Form(...)):
    u=require_user(request,('scout',));check_token(request,csrf)
    with db() as con:
        con.execute('BEGIN IMMEDIATE')
        a=assignment_for(con,aid,u)
        if not a:raise HTTPException(404)
        if a['purpose']!='club':raise HTTPException(403)
        if a['applications_paused']:raise HTTPException(403)
        if a['scout_id']:raise HTTPException(409,'Uppdraget är redan tillsatt.')
        con.execute('INSERT OR IGNORE INTO applications(assignment_id,scout_id,created_at) VALUES (?,?,?)',(aid,u['id'],datetime.now().isoformat(timespec='minutes')))
    notice(request,'Intresseanmälan skickad till Andrablicken.')
    return go(f'/assignments/{aid}')

def assign_selected(request,aid,csrf,values):
    require_user(request,('admin',));check_token(request,csrf)
    ids=scout_choices(values)
    if not ids:
        notice(request,'Välj minst en scout för att tilldela uppdraget.')
        return go(f'/assignments/{aid}')
    with db() as con:
        con.execute('BEGIN IMMEDIATE')
        count=add_scouts(con,aid,ids)
    if count==0:notice(request,'De valda scouterna har redan uppdraget.')
    elif count==1:notice(request,'Uppdraget har tilldelats en scout.')
    else:notice(request,f'Uppdraget har tilldelats {count} scouter.')
    return go(f'/assignments/{aid}')

@app.post('/assignments/{aid}/assign')
async def assign_many(request:Request,aid:int,csrf:str=Form(...),scout_id:list[str]|None=Form(None)):
    return assign_selected(request,aid,csrf,scout_id)

@app.post('/assignments/{aid}/assign/{scout_id}')
async def assign(request:Request,aid:int,scout_id:int,csrf:str=Form(...)):
    return assign_selected(request,aid,csrf,[str(scout_id)])

@app.post('/assignments/{aid}/unassign/{scout_id}')
async def unassign(request:Request,aid:int,scout_id:int,csrf:str=Form(...)):
    require_user(request,('admin',));check_token(request,csrf)
    with db() as con:
        con.execute('BEGIN IMMEDIATE')
        a=con.execute('SELECT scout_id,purpose FROM assignments WHERE id=?',(aid,)).fetchone()
        if not a:raise HTTPException(404)
        if a['purpose']!='club':raise HTTPException(403,'Examinationer är personliga.')
        if a['scout_id']==scout_id:
            # Keep the first slot filled while anyone is still assigned.
            next_scout=con.execute('''SELECT scout_id FROM additional_scouts
                WHERE assignment_id=? ORDER BY scout_id LIMIT 1''',(aid,)).fetchone()
            if next_scout:
                con.execute('DELETE FROM additional_scouts WHERE assignment_id=? AND scout_id=?',(aid,next_scout[0]))
            con.execute('UPDATE assignments SET scout_id=?,applications_paused=? WHERE id=?',
                        (next_scout[0] if next_scout else None,int(not next_scout),aid))
        else:
            deleted=con.execute('DELETE FROM additional_scouts WHERE assignment_id=? AND scout_id=?',(aid,scout_id))
            if not deleted.rowcount:raise HTTPException(409,'Scouten är inte längre tilldelad uppdraget.')
        # A previously accepted application must not return to the pending queue.
        con.execute('DELETE FROM applications WHERE assignment_id=? AND scout_id=?',(aid,scout_id))
    notice(request,'Scouten har tagits bort från uppdraget. Befintliga rapporter finns kvar.')
    return go(f'/assignments/{aid}')

@app.post('/assignments/{aid}/open-applications')
async def open_applications(request:Request,aid:int,csrf:str=Form(...)):
    require_user(request,('admin',));check_token(request,csrf)
    with db() as con:
        changed=con.execute('''UPDATE assignments SET applications_paused=0
            WHERE id=? AND purpose='club' AND scout_id IS NULL AND applications_paused=1
            AND NOT EXISTS (SELECT 1 FROM reports WHERE assignment_id=? AND status='approved')''',(aid,aid))
        if not changed.rowcount:raise HTTPException(409,'Uppdraget kan inte öppnas för ansökningar.')
    notice(request,'Uppdraget är öppet för ansökningar.')
    return go(f'/assignments/{aid}')

@app.post('/assignments/{aid}/video')
async def edit_video(request:Request,aid:int,video_url:str=Form(''),csrf:str=Form(...)):
    u=require_user(request,('admin','club'));check_token(request,csrf)
    with db() as con:a=assignment_for(con,aid,u)
    if not a:raise HTTPException(404)
    if u['role']=='club' and a['club_id']!=u['club_id']:raise HTTPException(403)
    video=safe_video_url(video_url)
    if video_url.strip() and not video:raise HTTPException(400,'Felaktig videolänk.')
    with db() as con:con.execute('UPDATE assignments SET video_url=? WHERE id=?',(video,aid))
    notice(request,'Videolänken uppdaterad. Kontrollera att scouten har rätt behörighet hos videoleverantören.')
    return go(f'/assignments/{aid}')

def player_language(value):
    if value not in ('sv','en'):
        raise HTTPException(400,'Välj svenska eller engelska som PDF-språk.')
    return value


@app.post('/assignments/{aid}/reports')
async def create_report(request:Request,aid:int,kind:str=Form(...),csrf:str=Form(...),pdf_language:str=Form('sv')):
    u=require_user(request,('scout','admin'));check_token(request,csrf)
    if kind not in ('player','opposition'):raise HTTPException(400)
    now=datetime.now().isoformat(timespec='minutes')
    with db() as con:
        con.execute('BEGIN IMMEDIATE')
        a=assignment_for(con,aid,u)
        if not a:raise HTTPException(404)
        if not can_access_assignment(u,a,full=True):raise HTTPException(403)
        if a['purpose']=='club' and a['completed']:
            raise HTTPException(409,'Uppdraget är slutfört. Be en administratör att öppna den godkända rapporten för komplettering.')
        payload={'scout_name':u['name'],'match_date':a['match_date'],'source':a['video_url']}
        if kind=='player':payload['pdf_language']=player_language(pdf_language)
        con.execute("INSERT INTO reports(assignment_id,scout_id,kind,payload,status,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",(aid,u['id'],kind,json.dumps(payload,ensure_ascii=False),'draft',now,now))
        rid=con.execute('SELECT last_insert_rowid() AS id').fetchone()['id']
    return go(f'/reports/{rid}/edit')

@app.get('/reports/{rid}/edit',response_class=HTMLResponse)
def edit_report(request:Request,rid:int):
    u=require_user(request,('scout','admin'));r=fetch_report(rid)
    if not r:raise HTTPException(404)
    if not can_view_report(u,r):raise HTTPException(403)
    if r['status'] in ('approved','submitted'):raise HTTPException(409,'Rapporten är låst under granskning eller efter godkännande.')
    with db() as con:academy_exam=con.execute('SELECT id,status FROM academy_examinations WHERE report_id=?',(rid,)).fetchone()
    can_analyze = False
    if not academy_exam and ai.configured(u):
        with db() as con:
            try:
                ai.authorized(con,u,rid)
                can_analyze = True
            except HTTPException:
                pass
    return page(request,'edit_report.html',r=r,payload=json.loads(r['payload']),chapters=editor_chapters(r['kind']),time_evidence_fields=TIME_EVIDENCE_FIELDS,academy_exam=academy_exam,can_analyze=can_analyze)


@app.get('/reports/{rid}/ai')
def analyze_page(request: Request, rid: int):
    user = require_user(request, ('scout',))
    with db() as con:
        report = ai.authorized(con, user, rid)
        labels = dict(PLAYER_FIELDS if report['kind']=='player' else OPP_FIELDS)
        response = page(request, 'second_look.html', r=report, labels=labels, moments=ai.moments(report),
                        source=ai.source(report), enabled=bool(os.getenv('ANDRABLICKEN_OPENAI_API_KEY','').strip()))
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response


@app.get('/reports/{rid}/ai/status')
def analyze_status(request: Request, rid: int):
    user = require_user(request, ('scout',))
    with db() as con:
        report = ai.authorized(con, user, rid)
        con.execute("""UPDATE second_looks SET state='failed', reason='Avbruten körning'
            WHERE report_id=? AND state='pending' AND created<unixepoch()-600""", (rid,))
        return JSONResponse({'remaining':ai.remaining(con, report), 'items':ai.history(con,rid)},
                            headers={'Cache-Control':'no-store'})


@app.post('/reports/{rid}/ai', status_code=202)
async def analyze_start(request: Request, rid: int, tasks: BackgroundTasks):
    user = require_user(request, ('scout',))
    check_token(request, request.headers.get('x-csrf-token',''))
    with db() as con:
        ai.authorized(con, user, rid)
    if not os.getenv('ANDRABLICKEN_OPENAI_API_KEY','').strip():
        raise HTTPException(503, 'Förhandsvisning är aktiv. API-nyckel saknas.')
    if request.headers.get('content-type','').split(';')[0] != 'application/json':
        raise HTTPException(415)
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > ai.MAX_BYTES:
            raise HTTPException(413, 'Bildserien är för stor.')
        raw.extend(chunk)
    try:
        data = json.loads(raw)
        if not isinstance(data,dict):
            raise ValueError()
    except (ValueError, RecursionError):
        raise HTTPException(400, 'Ogiltigt underlag.') from None
    frames = await run_in_threadpool(ai.frames_from, data)
    with db() as con:
        job, note = ai.reserve(con, user, rid, data)
    tasks.add_task(ai.analyze, db, job, frames, data['focus'], note, data['center'])
    return {'id':job}


@app.post('/reports/{rid}/ai/{job}/decision')
def analyze_decision(request: Request, rid: int, job: int, choice: str=Form(...), csrf: str=Form(...)):
    user = require_user(request, ('scout',))
    check_token(request, csrf)
    with db() as con:
        ai.decide(con,user,rid,job,choice)
    return {'ok':True}

@app.post('/reports/{rid}/save')
async def save_report(request:Request,rid:int):
    u=require_user(request,('scout','admin'));r=fetch_report(rid)
    if not r:raise HTTPException(404)
    if not can_view_report(u,r):raise HTTPException(403)
    if r['status'] in ('approved','submitted'):raise HTTPException(409,'Rapporten är låst.')
    form=await request.form();check_token(request,str(form.get('csrf','')))
    kind=r['kind'];fields=PLAYER_FIELDS if kind=='player' else OPP_FIELDS
    changes={key:str(form[key]).strip()[:10000] for key,_ in fields if key in form}
    if 'tactics' in form:
        raw_tactics=str(form['tactics'])[:120000]
        changes['tactics']=json.dumps(normalize_tactics(raw_tactics),separators=(',',':'))
    action=str(form.get('action','save'))
    now=datetime.now().isoformat(timespec='minutes')
    with db() as con:
        r=lock_editable_report(con,u,rid)
        payload=json.loads(r['payload'])
        payload.update(changes)
        if kind=='player':
            payload['pdf_language']=player_language(form.get('pdf_language',payload.get('pdf_language','sv')))
        exam=con.execute('SELECT id,enrollment_id FROM academy_examinations WHERE report_id=?',(rid,)).fetchone()
        issues=[]
        if action=='submit':
            if exam:
                issues=_academy_exam_issues(kind,payload)
            elif not (payload.get('recommendation') or payload.get('summary')):
                issues.append('Skriv en rekommendation eller slutsats.' if kind=='opposition' else 'Skriv en rekommendation.')
        status='submitted' if action=='submit' and not issues else 'draft'
        review_note=r['review_note'] if issues or action=='ai' else ''
        con.execute('UPDATE reports SET payload=?,status=?,review_note=?,updated_at=? WHERE id=?',(json.dumps(payload,ensure_ascii=False),status,review_note,now,rid))
        if exam and action=='submit':
            if issues:
                academy_audit(con,u['id'],'examination_validation_failed','academy_examination',exam['id'],{'report_id':rid,'issues':issues})
            else:
                con.execute("UPDATE academy_examinations SET status='submitted',submitted_at=? WHERE id=?",(now,exam['id']))
                con.execute("UPDATE academy_enrollments SET status='submitted' WHERE id=?",(exam['enrollment_id'],))
                academy_audit(con,u['id'],'examination_submitted','academy_examination',exam['id'],{'report_id':rid})
    if issues:
        notice(request,'Rapporten sparades, men kan inte skickas in ännu: '+' '.join(issues))
        return go(f'/reports/{rid}/edit')
    notice(request,'Rapporten skickades för granskning.' if action=='submit' else 'Utkastet sparades.')
    if action=='ai' and not exam and ai.configured(u):
        return go(f'/reports/{rid}/ai')
    return go(f'/reports/{rid}' if action=='submit' else f'/reports/{rid}/edit')

@app.get('/reports/{rid}',response_class=HTMLResponse)
def report_detail(request:Request,rid:int):
    u=require_user(request);r=fetch_report(rid)
    if not r:raise HTTPException(404)
    if not can_view_report(u,r):raise HTTPException(403)
    with db() as con:academy_exam=con.execute('SELECT id,status,total_score,feedback FROM academy_examinations WHERE report_id=?',(rid,)).fetchone()
    with db() as con:
        looks=ai.history(con,rid) if u['role']=='admin' and not academy_exam else []
    return page(request,'report.html',r=r,payload=json.loads(r['payload']),academy_exam=academy_exam,looks=looks)

@app.get('/reports/{rid}/pdf')
def report_pdf(request:Request,rid:int,preview:bool=False,language:str|None=None):
    u=require_user(request);r=fetch_report(rid)
    if not r:raise HTTPException(404)
    if not can_view_report(u,r):raise HTTPException(403)
    data=json.loads(r['payload'])
    if r['kind']=='player' and language is not None:
        data['pdf_language']=player_language(language)
    body=render_pdf(r['kind'],data)
    filename=f'andrablicken-{r["kind"]}-rapport-{rid}.pdf'
    disposition='inline' if preview else 'attachment'
    return Response(body,media_type='application/pdf',headers={
        'Content-Disposition':f'{disposition}; filename="{filename}"','Cache-Control':'private, no-store'})

@app.get('/reports/{rid}/attachment')
def report_attachment(request:Request,rid:int,preview:bool=False):
    u=require_user(request);r=fetch_report(rid)
    if not r or not r['uploaded_file']:raise HTTPException(404)
    if not can_view_report(u,r):raise HTTPException(403)
    path=UPLOADS/Path(r['uploaded_file']).name
    if not path.exists():raise HTTPException(404)
    return FileResponse(path,media_type='application/pdf',filename=f'bilaga-rapport-{rid}.pdf',
        content_disposition_type='inline' if preview else 'attachment',headers={'Cache-Control':'private, no-store'})

@app.post('/reports/{rid}/attachment')
async def upload_attachment(request:Request,rid:int,file:UploadFile=File(...),csrf:str=Form(...),return_to:str=Form('')):
    u=require_user(request,('scout','admin'));check_token(request,csrf);r=fetch_report(rid)
    if not r:raise HTTPException(404)
    if not can_view_report(u,r):raise HTTPException(403)
    if r['status'] not in ('draft','changes_requested'):raise HTTPException(409,'Rapporten kan inte ändras nu.')
    if not file.filename or not file.filename.lower().endswith('.pdf'):raise HTTPException(400,'Endast PDF är tillåtet.')
    content=await file.read(8*1024*1024+1)
    if len(content)>8*1024*1024 or not content.startswith(b'%PDF-'):
        raise HTTPException(400,'Filen måste vara en PDF på högst 8 MB.')
    fname=uuid.uuid4().hex+'.pdf'
    with db() as con:
        r=lock_editable_report(con,u,rid)
        old=r['uploaded_file']
        (UPLOADS/fname).write_bytes(content)
        con.execute('UPDATE reports SET uploaded_file=?,updated_at=? WHERE id=?',(fname,datetime.now().isoformat(timespec='minutes'),rid))
    if old:
        try:(UPLOADS/Path(old).name).unlink(missing_ok=True)
        except OSError:pass
    notice(request,'PDF-bilagan uppladdad. Den blir synlig för klubben efter godkännande.')
    return go('/mallbibliotek' if return_to=='mallbibliotek' else f'/reports/{rid}/edit')

@app.post('/reports/{rid}/review')
async def review_report(request:Request,rid:int,decision:str=Form(...),review_note:str=Form(''),delivery_note:str=Form(''),csrf:str=Form(...)):
    require_user(request,('admin',));check_token(request,csrf);r=fetch_report(rid)
    if not r:raise HTTPException(404)
    with db() as con:
        if con.execute('SELECT 1 FROM academy_examinations WHERE report_id=?',(rid,)).fetchone():
            raise HTTPException(409,'Academy-examinationer bedöms i Academys granskningskö.')
    if decision not in ('approve','changes'):raise HTTPException(400)
    if r['status'] not in ('submitted','approved'):raise HTTPException(409,'Rapporten är inte inskickad.')
    status='approved' if decision=='approve' else 'changes_requested'
    with db() as con:
        updated=con.execute('UPDATE reports SET status=?,review_note=?,delivery_note=?,updated_at=? WHERE id=? AND status=?',
            (status,review_note.strip()[:3000],delivery_note.strip()[:3000] if decision=='approve' else '',datetime.now().isoformat(timespec='minutes'),rid,r['status']))
        if not updated.rowcount:
            raise HTTPException(409,'Rapportens status har ändrats. Ladda om sidan.')
    notice(request,'Rapporten godkänd och synlig för klubben.' if decision=='approve' else 'Ändringar begärda. Scouten kan redigera igen.')
    return go(f'/reports/{rid}')

def _choices(value):
    try:
        parsed=json.loads(value or '[]')
        return parsed if isinstance(parsed,list) else []
    except (ValueError,TypeError):return []

def _academy_enrollment(con,course_id,user_id):
    return con.execute('SELECT * FROM academy_enrollments WHERE course_id=? AND user_id=?',(course_id,user_id)).fetchone()

def _academy_report_points(value):
    return [part.strip(' \t-•0123456789.)') for part in re.split(r'[\r\n;]+',str(value or '')) if part.strip(' \t-•0123456789.)')]

def _academy_exam_issues(kind,payload):
    observation_key='events' if kind=='player' else 'observations'
    timestamps=set(re.findall(r'(?<!\d)(?:\d{1,3}):[0-5]\d(?!\d)',payload.get(observation_key,'')))
    uncertainty_key='confidence' if kind=='player' else 'limitations'
    issues=[]
    if len(timestamps)<5:issues.append(f'Minst fem olika tidsstämplade observationer krävs ({len(timestamps)} hittades).')
    if len(_academy_report_points(payload.get('strengths')))<2:issues.append('Beskriv minst två styrkor på separata rader.')
    if len(_academy_report_points(payload.get('weaknesses')))<2:issues.append('Beskriv minst två begränsningar eller utvecklingsområden på separata rader.')
    if len(payload.get('recommendation','').strip())<20:issues.append('Skriv en konkret rekommendation på minst 20 tecken.')
    if len(payload.get(uncertainty_key,'').strip())<20:issues.append('Beskriv osäkerhet och observationsunderlag på minst 20 tecken.')
    return issues

def _academy_publish_issues(con,course_id):
    course=con.execute('SELECT * FROM academy_courses WHERE id=?',(course_id,)).fetchone()
    if not course:return ['Kursen finns inte.']
    issues=[]
    if len(course['title'].strip())<3:issues.append('Kursen saknar en tydlig titel.')
    if len(course['summary'].strip())<40:issues.append('Kursbeskrivningen måste vara minst 40 tecken.')
    if course['estimated_minutes']<=0:issues.append('Studietid måste anges.')
    if course['access_type']=='paid' and course['price_ore']<=0:issues.append('En betald kurs måste ha ett pris.')
    modules=con.execute('SELECT * FROM academy_modules WHERE course_id=? ORDER BY position',(course_id,)).fetchall()
    if not modules:issues.append('Kursen måste ha minst en modul.')
    for module in modules:
        if module['status']!='published':issues.append(f'Modul {module["position"]} är inte publiceringsklar.')
        lessons=con.execute('SELECT * FROM academy_lessons WHERE module_id=? ORDER BY position',(module['id'],)).fetchall()
        if not lessons:issues.append(f'Modul {module["position"]} saknar lektioner.')
        for lesson in lessons:
            prefix=f'Lektion {module["position"]}.{lesson["position"]}'
            if lesson['status']!='published':issues.append(prefix+' är inte publiceringsklar.')
            if min(len(lesson['learning_objective'].strip()),len(lesson['body'].strip()),len(lesson['exercise'].strip()))<10:
                issues.append(prefix+' saknar lärandemål, undervisningsmaterial eller övning.')
            if not con.execute('SELECT 1 FROM academy_lesson_questions WHERE lesson_id=?',(lesson['id'],)).fetchone():issues.append(prefix+' saknar kunskapsfråga.')
    quiz_count=con.execute('SELECT COUNT(*) AS c FROM academy_quiz_questions WHERE course_id=?',(course_id,)).fetchone()['c']
    if quiz_count<10:issues.append(f'Kunskapstestet måste ha minst 10 frågor ({quiz_count} finns).')
    return issues

def _academy_lesson_snapshot(con,lesson_id):
    lesson=con.execute('SELECT * FROM academy_lessons WHERE id=?',(lesson_id,)).fetchone()
    if not lesson:return None
    question=con.execute('SELECT question,choices_json,correct_index,explanation FROM academy_lesson_questions WHERE lesson_id=?',(lesson_id,)).fetchone()
    return {'lesson':dict(lesson),'question':dict(question) if question else None}

def _save_academy_lesson_version(con,lesson_id,admin_id):
    snapshot=_academy_lesson_snapshot(con,lesson_id)
    if not snapshot:return None
    number=con.execute('SELECT COALESCE(MAX(version_number),0)+1 AS n FROM academy_lesson_versions WHERE lesson_id=?',(lesson_id,)).fetchone()['n']
    con.execute('INSERT INTO academy_lesson_versions(lesson_id,version_number,content_json,created_by,created_at) VALUES (?,?,?,?,?)',
        (lesson_id,number,json.dumps(snapshot,ensure_ascii=False),admin_id,datetime.now().isoformat(timespec='minutes')))
    return number

@app.get('/courses',response_class=HTMLResponse)
def courses(request:Request):
    u=require_user(request,('scout','admin'))
    with db() as con:
        rows=con.execute('''SELECT c.*,e.id AS enrollment_id,e.status AS enrollment_status,
            (SELECT COUNT(*) FROM academy_modules m WHERE m.course_id=c.id) AS module_count,
            (SELECT COUNT(*) FROM academy_lessons l JOIN academy_modules m ON m.id=l.module_id WHERE m.course_id=c.id) AS lesson_count,
            (SELECT COUNT(*) FROM academy_lesson_progress p WHERE p.enrollment_id=e.id AND p.completed_at IS NOT NULL) AS completed_lessons,
            (SELECT l.id FROM academy_lessons l JOIN academy_modules m ON m.id=l.module_id
                LEFT JOIN academy_lesson_progress p ON p.lesson_id=l.id AND p.enrollment_id=e.id
                WHERE m.course_id=c.id AND p.completed_at IS NULL ORDER BY m.position,l.position LIMIT 1) AS resume_lesson_id,
            (SELECT MAX(activity_at) FROM (
                SELECT p.updated_at AS activity_at FROM academy_lesson_progress p WHERE p.enrollment_id=e.id
                UNION ALL SELECT q.created_at FROM academy_quiz_attempts q WHERE q.enrollment_id=e.id
                UNION ALL SELECT COALESCE(x.reviewed_at,x.submitted_at,x.created_at) FROM academy_examinations x WHERE x.enrollment_id=e.id
            )) AS last_activity
            FROM academy_courses c LEFT JOIN academy_enrollments e ON e.course_id=c.id AND e.user_id=?
            WHERE c.status<>'archived' ORDER BY c.id''',(u['id'],)).fetchall()
    return page(request,'courses.html',courses=rows)

@app.get('/courses/{slug}',response_class=HTMLResponse)
def course_detail(request:Request,slug:str):
    u=require_user(request,('scout','admin'))
    with db() as con:
        course=con.execute('SELECT * FROM academy_courses WHERE slug=?',(slug,)).fetchone()
        if not course:raise HTTPException(404)
        modules=con.execute('SELECT * FROM academy_modules WHERE course_id=? ORDER BY position',(course['id'],)).fetchall()
        lessons=con.execute('''SELECT l.*,m.position AS module_position,m.title AS module_title
            FROM academy_lessons l JOIN academy_modules m ON m.id=l.module_id
            WHERE m.course_id=? ORDER BY m.position,l.position''',(course['id'],)).fetchall()
        enrollment=_academy_enrollment(con,course['id'],u['id'])
        progress={r['lesson_id']:r for r in con.execute('SELECT * FROM academy_lesson_progress WHERE enrollment_id=?',(enrollment['id'],)).fetchall()} if enrollment else {}
        quiz=con.execute('SELECT * FROM academy_quiz_attempts WHERE enrollment_id=? ORDER BY id DESC LIMIT 1',(enrollment['id'],)).fetchone() if enrollment else None
        exam=con.execute('SELECT * FROM academy_examinations WHERE enrollment_id=? ORDER BY id DESC LIMIT 1',(enrollment['id'],)).fetchone() if enrollment else None
        certificate=con.execute('SELECT * FROM academy_certificates WHERE enrollment_id=? AND revoked_at IS NULL',(enrollment['id'],)).fetchone() if enrollment else None
        interest=con.execute('SELECT * FROM academy_course_interest WHERE course_id=? AND user_id=?',(course['id'],u['id'])).fetchone() if u['role']=='scout' else None
    available=course['slug']=='introduktion-fotbollsscouting' and course['access_type']=='free'
    resume_lesson=next((lesson for lesson in lessons if not progress.get(lesson['id']) or not progress[lesson['id']]['completed_at']),None) if enrollment else None
    activity_dates=[row['updated_at'] for row in progress.values() if row['updated_at']]
    if quiz:activity_dates.append(quiz['created_at'])
    if exam:activity_dates.append(exam['reviewed_at'] or exam['submitted_at'] or exam['created_at'])
    last_activity=max(activity_dates) if activity_dates else None
    return page(request,'course_detail.html',course=course,modules=modules,lessons=lessons,enrollment=enrollment,progress=progress,quiz=quiz,exam=exam,certificate=certificate,available=available,interest=interest,resume_lesson=resume_lesson,last_activity=last_activity)

@app.post('/courses/{course_id}/enroll')
async def academy_enroll(request:Request,course_id:int,csrf:str=Form(...)):
    u=require_user(request,('scout',));check_token(request,csrf)
    with db() as con:
        course=con.execute('SELECT * FROM academy_courses WHERE id=?',(course_id,)).fetchone()
        if not course:raise HTTPException(404)
        if course['slug']!='introduktion-fotbollsscouting' or course['access_type']!='free':raise HTTPException(409,'Kursen är inte öppen för registrering.')
        now=datetime.now().isoformat(timespec='minutes')
        con.execute("INSERT OR IGNORE INTO academy_enrollments(course_id,user_id,status,enrolled_at) VALUES (?,?,'in_progress',?)",(course_id,u['id'],now))
        enrollment=_academy_enrollment(con,course_id,u['id']);academy_audit(con,u['id'],'enrolled','academy_enrollment',enrollment['id'],{'course_id':course_id})
    notice(request,'Du är registrerad på den kostnadsfria grundkursen.')
    return go(f'/courses/{course["slug"]}')

@app.post('/courses/{course_id}/interest')
async def academy_course_interest(request:Request,course_id:int,csrf:str=Form(...)):
    u=require_user(request,('scout',));check_token(request,csrf)
    with db() as con:
        course=con.execute('SELECT * FROM academy_courses WHERE id=?',(course_id,)).fetchone()
        if not course:raise HTTPException(404)
        if course['access_type']!='paid' or course['status']=='archived':raise HTTPException(409,'Kursen tar inte emot intresseanmälningar.')
        now=datetime.now().isoformat(timespec='minutes')
        cursor=con.execute('INSERT OR IGNORE INTO academy_course_interest(course_id,user_id,created_at) VALUES (?,?,?)',(course_id,u['id'],now))
        interest=con.execute('SELECT id FROM academy_course_interest WHERE course_id=? AND user_id=?',(course_id,u['id'])).fetchone()
        if cursor.rowcount:academy_audit(con,u['id'],'course_interest_registered','academy_course_interest',interest['id'],{'course_id':course_id})
    notice(request,'Tack! Vi meddelar dig när anmälan till kursen öppnar.' if cursor.rowcount else 'Du står redan på intresselistan för kursen.')
    return go(f'/courses/{course["slug"]}')

@app.get('/courses/lessons/{lesson_id}',response_class=HTMLResponse)
def academy_lesson(request:Request,lesson_id:int):
    u=require_user(request,('scout','admin'))
    with db() as con:
        lesson=con.execute('''SELECT l.*,m.course_id,m.title AS module_title,c.slug AS course_slug,c.title AS course_title
            FROM academy_lessons l JOIN academy_modules m ON m.id=l.module_id JOIN academy_courses c ON c.id=m.course_id
            WHERE l.id=?''',(lesson_id,)).fetchone()
        if not lesson:raise HTTPException(404)
        enrollment=_academy_enrollment(con,lesson['course_id'],u['id'])
        if u['role']!='admin' and not enrollment:raise HTTPException(403,'Registrera dig på kursen först.')
        progress=con.execute('SELECT * FROM academy_lesson_progress WHERE enrollment_id=? AND lesson_id=?',(enrollment['id'],lesson_id)).fetchone() if enrollment else None
        question=con.execute('SELECT * FROM academy_lesson_questions WHERE lesson_id=?',(lesson_id,)).fetchone()
        siblings=con.execute('''SELECT l.id,l.title,l.position FROM academy_lessons l JOIN academy_modules m ON m.id=l.module_id
            WHERE m.course_id=? ORDER BY m.position,l.position''',(lesson['course_id'],)).fetchall()
    question_data=dict(question) if question else None
    if question_data:question_data['choices']=_choices(question_data['choices_json'])
    return page(request,'academy_lesson.html',lesson=lesson,progress=progress,question=question_data,siblings=siblings,enrollment=enrollment)

@app.get('/courses/lesson/{idx}')
def legacy_academy_lesson(request:Request,idx:int):
    require_user(request,('scout','admin'))
    with db() as con:lesson=con.execute('''SELECT l.id FROM academy_lessons l JOIN academy_modules m ON m.id=l.module_id
        JOIN academy_courses c ON c.id=m.course_id WHERE c.slug='introduktion-fotbollsscouting' AND l.position=?''',(idx+1,)).fetchone()
    if not lesson:raise HTTPException(404)
    return go(f'/courses/lessons/{lesson["id"]}')

@app.post('/api/academy/lessons/{lesson_id}/progress')
async def academy_save_progress(request:Request,lesson_id:int):
    u=require_user(request,('scout',));check_token(request,request.headers.get('x-csrf-token',''))
    try:data=await request.json()
    except ValueError:raise HTTPException(400,'Ogiltig JSON.')
    reflection=str(data.get('reflection','')).strip()[:5000];answer=data.get('answer_index')
    with db() as con:
        lesson=con.execute('''SELECT l.id,m.course_id FROM academy_lessons l JOIN academy_modules m ON m.id=l.module_id WHERE l.id=?''',(lesson_id,)).fetchone()
        if not lesson:raise HTTPException(404)
        enrollment=_academy_enrollment(con,lesson['course_id'],u['id'])
        if not enrollment:raise HTTPException(403)
        question=con.execute('SELECT * FROM academy_lesson_questions WHERE lesson_id=?',(lesson_id,)).fetchone()
        answer_index=int(answer) if str(answer).lstrip('-').isdigit() else None
        is_correct=bool(question and answer_index==question['correct_index'])
        completed=bool(len(reflection)>=10 and is_correct)
        now=datetime.now().isoformat(timespec='minutes')
        con.execute('''INSERT INTO academy_lesson_progress(enrollment_id,lesson_id,reflection,answer_index,is_correct,completed_at,updated_at)
            VALUES (?,?,?,?,?,?,?) ON CONFLICT(enrollment_id,lesson_id) DO UPDATE SET
            reflection=excluded.reflection,answer_index=excluded.answer_index,is_correct=excluded.is_correct,
            completed_at=CASE WHEN academy_lesson_progress.completed_at IS NOT NULL THEN academy_lesson_progress.completed_at ELSE excluded.completed_at END,
            updated_at=excluded.updated_at''',(enrollment['id'],lesson_id,reflection,answer_index,int(is_correct),now if completed else None,now))
        if completed:academy_audit(con,u['id'],'lesson_completed','academy_lesson',lesson_id,{'enrollment_id':enrollment['id']})
    return JSONResponse({'saved':True,'correct':is_correct if answer_index is not None else None,'completed':completed,'explanation':question['explanation'] if answer_index is not None and question else ''})

@app.get('/courses/{course_id}/quiz',response_class=HTMLResponse)
def academy_quiz(request:Request,course_id:int):
    u=require_user(request,('scout','admin'))
    with db() as con:
        course=con.execute('SELECT * FROM academy_courses WHERE id=?',(course_id,)).fetchone()
        if not course:raise HTTPException(404)
        enrollment=_academy_enrollment(con,course_id,u['id'])
        if u['role']!='admin' and not enrollment:raise HTTPException(403)
        completed=con.execute('SELECT COUNT(*) AS c FROM academy_lesson_progress WHERE enrollment_id=? AND completed_at IS NOT NULL',(enrollment['id'],)).fetchone()['c'] if enrollment else 0
        total=con.execute('SELECT COUNT(*) AS c FROM academy_lessons l JOIN academy_modules m ON m.id=l.module_id WHERE m.course_id=?',(course_id,)).fetchone()['c']
        if u['role']!='admin' and completed<total:raise HTTPException(409,'Genomför alla lektioner först.')
        questions=[dict(q) for q in con.execute('SELECT * FROM academy_quiz_questions WHERE course_id=? ORDER BY position',(course_id,)).fetchall()]
    for question in questions:question['choices']=_choices(question['choices_json'])
    return page(request,'academy_quiz.html',course=course,questions=questions)

@app.post('/courses/{course_id}/quiz')
async def academy_submit_quiz(request:Request,course_id:int):
    u=require_user(request,('scout',));form=await request.form();check_token(request,str(form.get('csrf','')))
    with db() as con:
        course=con.execute('SELECT * FROM academy_courses WHERE id=?',(course_id,)).fetchone()
        enrollment=_academy_enrollment(con,course_id,u['id']) if course else None
        if not course or not enrollment:raise HTTPException(404)
        total_lessons=con.execute('SELECT COUNT(*) AS c FROM academy_lessons l JOIN academy_modules m ON m.id=l.module_id WHERE m.course_id=?',(course_id,)).fetchone()['c']
        completed=con.execute('SELECT COUNT(*) AS c FROM academy_lesson_progress WHERE enrollment_id=? AND completed_at IS NOT NULL',(enrollment['id'],)).fetchone()['c']
        if completed<total_lessons:raise HTTPException(409,'Genomför alla lektioner först.')
        questions=[dict(q) for q in con.execute('SELECT * FROM academy_quiz_questions WHERE course_id=? ORDER BY position',(course_id,)).fetchall()]
        answers=[int(form.get(f'q{q["id"]}',-1)) if str(form.get(f'q{q["id"]}',-1)).lstrip('-').isdigit() else -1 for q in questions]
        score=sum(1 for q,answer in zip(questions,answers) if answer==q['correct_index']);passed=score>=8 and len(questions)>=10
        now=datetime.now().isoformat(timespec='minutes')
        con.execute('INSERT INTO academy_quiz_attempts(enrollment_id,score,max_score,passed,answers_json,created_at) VALUES (?,?,?,?,?,?)',(enrollment['id'],score,len(questions),int(passed),json.dumps(answers),now))
        if passed and enrollment['status']=='in_progress':con.execute("UPDATE academy_enrollments SET status='quiz_passed' WHERE id=?",(enrollment['id'],))
        academy_audit(con,u['id'],'quiz_submitted','academy_enrollment',enrollment['id'],{'score':score,'max':len(questions),'passed':passed})
    results=[]
    for q,answer in zip(questions,answers):
        q['choices']=_choices(q['choices_json']);q['answer']=answer;results.append(q)
    return page(request,'academy_quiz_result.html',course=course,score=score,total=len(questions),passed=passed,results=results)

@app.post('/courses/{course_id}/examination/start')
async def academy_start_exam(request:Request,course_id:int,kind:str=Form(...),csrf:str=Form(...),pdf_language:str=Form('sv')):
    u=require_user(request,('scout',));check_token(request,csrf)
    if kind not in ('player','opposition'):raise HTTPException(400)
    with db() as con:
        course=con.execute('SELECT * FROM academy_courses WHERE id=?',(course_id,)).fetchone();enrollment=_academy_enrollment(con,course_id,u['id']) if course else None
        if not course or not enrollment:raise HTTPException(404)
        latest=con.execute('SELECT * FROM academy_quiz_attempts WHERE enrollment_id=? AND passed=1 ORDER BY id DESC LIMIT 1',(enrollment['id'],)).fetchone()
        completed=con.execute('SELECT COUNT(*) AS c FROM academy_lesson_progress WHERE enrollment_id=? AND completed_at IS NOT NULL',(enrollment['id'],)).fetchone()['c']
        total=con.execute('SELECT COUNT(*) AS c FROM academy_lessons l JOIN academy_modules m ON m.id=l.module_id WHERE m.course_id=?',(course_id,)).fetchone()['c']
        if not latest or completed<total:raise HTTPException(409,'Lektioner och kunskapstest måste vara godkända först.')
        existing=con.execute("SELECT * FROM academy_examinations WHERE enrollment_id=? AND status<>'failed' ORDER BY id DESC LIMIT 1",(enrollment['id'],)).fetchone()
        if existing:return go(f'/reports/{existing["report_id"]}/edit' if existing['status'] in ('draft','changes_requested') else f'/reports/{existing["report_id"]}')
        con.execute("INSERT OR IGNORE INTO clubs(name) VALUES ('Andrablicken Academy')")
        club_id=con.execute("SELECT id FROM clubs WHERE name='Andrablicken Academy'").fetchone()['id'];now=datetime.now().isoformat(timespec='minutes')
        instructions='Praktisk Academy-examination. Analysera endast en match du har rätt att se. Rapporten ska innehålla minst fem tidsstämplade observationer, två styrkor, två begränsningar, konkreta rekommendationer samt redovisad osäkerhet.'
        con.execute('''INSERT INTO assignments(club_id,title,fixture,match_date,deadline,video_url,instructions,scout_request,scout_id,created_at,purpose)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)''',(club_id,f'Academy-examination: {course["title"]}','Egen behörig match','','','',instructions,'',u['id'],now,'academy'))
        assignment_id=con.execute('SELECT last_insert_rowid() AS id').fetchone()['id']
        payload={'scout_name':u['name'],'game_context':instructions}
        if kind=='player':payload['pdf_language']=player_language(pdf_language)
        con.execute("INSERT INTO reports(assignment_id,scout_id,kind,payload,status,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",(assignment_id,u['id'],kind,json.dumps(payload,ensure_ascii=False),'draft',now,now))
        report_id=con.execute('SELECT last_insert_rowid() AS id').fetchone()['id']
        con.execute("INSERT INTO academy_examinations(enrollment_id,assignment_id,report_id,status,created_at) VALUES (?,?,?,'draft',?)",(enrollment['id'],assignment_id,report_id,now))
        exam_id=con.execute('SELECT last_insert_rowid() AS id').fetchone()['id'];academy_audit(con,u['id'],'examination_started','academy_examination',exam_id,{'report_id':report_id,'kind':kind})
    return go(f'/reports/{report_id}/edit')

@app.get('/admin/academy',response_class=HTMLResponse)
def admin_academy(request:Request):
    require_user(request,('admin',))
    with db() as con:
        courses=con.execute('''SELECT c.*,(SELECT COUNT(*) FROM academy_modules m WHERE m.course_id=c.id) AS module_count,
            (SELECT COUNT(*) FROM academy_lessons l JOIN academy_modules m ON m.id=l.module_id WHERE m.course_id=c.id) AS lesson_count,
            (SELECT COUNT(*) FROM academy_course_interest i WHERE i.course_id=c.id) AS interest_count
            FROM academy_courses c ORDER BY c.id''').fetchall()
        modules=con.execute('SELECT m.*,c.title AS course_title FROM academy_modules m JOIN academy_courses c ON c.id=m.course_id ORDER BY c.id,m.position').fetchall()
        lessons=con.execute('''SELECT l.id,l.module_id,l.position,l.title,l.status,m.course_id
            FROM academy_lessons l JOIN academy_modules m ON m.id=l.module_id ORDER BY m.course_id,m.position,l.position''').fetchall()
        interests=con.execute('''SELECT i.course_id,i.created_at,u.name,u.email FROM academy_course_interest i
            JOIN users u ON u.id=i.user_id ORDER BY i.created_at DESC''').fetchall()
        publish_issues={course['id']:_academy_publish_issues(con,course['id']) for course in courses}
    return page(request,'admin_academy.html',courses=courses,modules=modules,lessons=lessons,publish_issues=publish_issues,interests=interests)

@app.post('/admin/academy/courses')
async def admin_create_course(request:Request,title:str=Form(...),slug:str=Form(...),summary:str=Form(''),level:str=Form(''),access_type:str=Form('free'),price_ore:int=Form(0),estimated_minutes:int=Form(0),csrf:str=Form(...)):
    admin=require_user(request,('admin',));check_token(request,csrf)
    slug=re.sub(r'[^a-z0-9-]+','-',slug.strip().lower()).strip('-')[:80]
    if not title.strip() or not slug or access_type not in ('free','paid'):raise HTTPException(400)
    now=datetime.now().isoformat(timespec='minutes')
    with db() as con:
        try:con.execute("INSERT INTO academy_courses(slug,title,summary,level,access_type,price_ore,estimated_minutes,status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,'draft',?,?)",(slug,title.strip()[:160],summary[:2000],level[:80],access_type,max(0,price_ore),max(0,estimated_minutes),now,now))
        except sqlite3.IntegrityError:raise HTTPException(409,'Kursens slug finns redan.')
        course_id=con.execute('SELECT last_insert_rowid() AS id').fetchone()['id'];academy_audit(con,admin['id'],'course_created','academy_course',course_id)
    return go('/admin/academy')

@app.post('/admin/academy/courses/{course_id}')
async def admin_update_course(request:Request,course_id:int,title:str=Form(...),summary:str=Form(''),level:str=Form(''),access_type:str=Form(...),price_ore:int=Form(0),estimated_minutes:int=Form(0),status:str=Form(...),csrf:str=Form(...)):
    admin=require_user(request,('admin',));check_token(request,csrf)
    if access_type not in ('free','paid') or status not in ('draft','published','archived'):raise HTTPException(400)
    with db() as con:
        if not con.execute('SELECT 1 FROM academy_courses WHERE id=?',(course_id,)).fetchone():raise HTTPException(404)
        con.execute('UPDATE academy_courses SET title=?,summary=?,level=?,access_type=?,price_ore=?,estimated_minutes=?,status=?,updated_at=? WHERE id=?',(title.strip()[:160],summary[:2000],level[:80],access_type,max(0,price_ore),max(0,estimated_minutes),status,datetime.now().isoformat(timespec='minutes'),course_id))
        if status=='published':
            issues=_academy_publish_issues(con,course_id)
            if issues:raise HTTPException(409,'Kursen kan inte publiceras: '+' '.join(issues))
        academy_audit(con,admin['id'],'course_updated','academy_course',course_id,{'status':status})
    return go('/admin/academy')

@app.post('/admin/academy/modules')
async def admin_create_module(request:Request,course_id:int=Form(...),position:int=Form(...),title:str=Form(...),summary:str=Form(''),csrf:str=Form(...)):
    admin=require_user(request,('admin',));check_token(request,csrf)
    with db() as con:
        try:con.execute("INSERT INTO academy_modules(course_id,position,title,summary,status) VALUES (?,?,?,?,'draft')",(course_id,max(1,position),title.strip()[:160],summary[:2000]))
        except sqlite3.IntegrityError:raise HTTPException(409,'Modulpositionen används redan.')
        module_id=con.execute('SELECT last_insert_rowid() AS id').fetchone()['id'];academy_audit(con,admin['id'],'module_created','academy_module',module_id)
    return go('/admin/academy')

@app.post('/admin/academy/modules/{module_id}')
async def admin_update_module(request:Request,module_id:int,title:str=Form(...),summary:str=Form(''),status:str=Form(...),csrf:str=Form(...)):
    admin=require_user(request,('admin',));check_token(request,csrf)
    if status not in ('draft','published'):raise HTTPException(400)
    with db() as con:
        con.execute('UPDATE academy_modules SET title=?,summary=?,status=? WHERE id=?',(title.strip()[:160],summary[:2000],status,module_id));academy_audit(con,admin['id'],'module_updated','academy_module',module_id)
    return go('/admin/academy')

@app.post('/admin/academy/lessons')
async def admin_create_lesson(request:Request,module_id:int=Form(...),position:int=Form(...),slug:str=Form(...),title:str=Form(...),csrf:str=Form(...)):
    admin=require_user(request,('admin',));check_token(request,csrf);slug=re.sub(r'[^a-z0-9-]+','-',slug.strip().lower()).strip('-')[:80]
    with db() as con:
        try:con.execute("INSERT INTO academy_lessons(module_id,position,slug,title,status) VALUES (?,?,?,?,'draft')",(module_id,max(1,position),slug,title.strip()[:160]))
        except sqlite3.IntegrityError:raise HTTPException(409,'Lektionsslug eller position finns redan.')
        lesson_id=con.execute('SELECT last_insert_rowid() AS id').fetchone()['id'];academy_audit(con,admin['id'],'lesson_created','academy_lesson',lesson_id)
    return go(f'/admin/academy/lessons/{lesson_id}')

@app.get('/admin/academy/lessons/{lesson_id}',response_class=HTMLResponse)
def admin_edit_lesson(request:Request,lesson_id:int):
    require_user(request,('admin',))
    with db() as con:
        lesson=con.execute('''SELECT l.*,m.title AS module_title,c.title AS course_title FROM academy_lessons l JOIN academy_modules m ON m.id=l.module_id JOIN academy_courses c ON c.id=m.course_id WHERE l.id=?''',(lesson_id,)).fetchone()
        question=con.execute('SELECT * FROM academy_lesson_questions WHERE lesson_id=?',(lesson_id,)).fetchone()
        versions=con.execute('''SELECT v.id,v.version_number,v.created_at,u.name AS created_by_name
            FROM academy_lesson_versions v JOIN users u ON u.id=v.created_by
            WHERE v.lesson_id=? ORDER BY v.version_number DESC''',(lesson_id,)).fetchall()
    if not lesson:raise HTTPException(404)
    question_data=dict(question) if question else None
    if question_data:question_data['choices']=_choices(question_data['choices_json'])
    return page(request,'admin_academy_lesson.html',lesson=lesson,question=question_data,versions=versions)

@app.post('/admin/academy/lessons/{lesson_id}')
async def admin_update_lesson(request:Request,lesson_id:int,title:str=Form(...),learning_objective:str=Form(''),body:str=Form(''),example:str=Form(''),exercise:str=Form(''),video_url:str=Form(''),diagram_kind:str=Form('none'),status:str=Form('draft'),question_text:str=Form(''),choice_1:str=Form(''),choice_2:str=Form(''),choice_3:str=Form(''),correct_index:int=Form(0),explanation:str=Form(''),csrf:str=Form(...)):
    admin=require_user(request,('admin',));check_token(request,csrf)
    if status not in ('draft','published'):raise HTTPException(400)
    video=safe_video_url(video_url)
    if video_url.strip() and not video:raise HTTPException(400,'Videolänken måste börja med https:// eller http://')
    with db() as con:
        con.execute('UPDATE academy_lessons SET title=?,learning_objective=?,body=?,example=?,exercise=?,video_url=?,diagram_kind=?,status=? WHERE id=?',(title.strip()[:160],learning_objective[:2000],body[:20000],example[:8000],exercise[:8000],video,diagram_kind[:80],status,lesson_id))
        choices=[choice_1.strip(),choice_2.strip(),choice_3.strip()]
        if question_text.strip() and all(choices) and 0<=correct_index<len(choices):
            con.execute('''INSERT INTO academy_lesson_questions(lesson_id,question,choices_json,correct_index,explanation)
                VALUES (?,?,?,?,?) ON CONFLICT(lesson_id) DO UPDATE SET question=excluded.question,choices_json=excluded.choices_json,
                correct_index=excluded.correct_index,explanation=excluded.explanation''',(lesson_id,question_text.strip()[:1000],json.dumps(choices,ensure_ascii=False),correct_index,explanation[:3000]))
        version_number=_save_academy_lesson_version(con,lesson_id,admin['id'])
        academy_audit(con,admin['id'],'lesson_updated','academy_lesson',lesson_id,{'version':version_number})
    notice(request,'Lektionen har sparats som '+status+'.');return go(f'/admin/academy/lessons/{lesson_id}')

@app.post('/admin/academy/lessons/{lesson_id}/versions/{version_id}/restore')
async def admin_restore_lesson_version(request:Request,lesson_id:int,version_id:int,csrf:str=Form(...)):
    admin=require_user(request,('admin',));check_token(request,csrf)
    with db() as con:
        version=con.execute('SELECT * FROM academy_lesson_versions WHERE id=? AND lesson_id=?',(version_id,lesson_id)).fetchone()
        if not version:raise HTTPException(404)
        try:snapshot=json.loads(version['content_json']);lesson=snapshot['lesson'];question=snapshot.get('question')
        except (ValueError,KeyError,TypeError):raise HTTPException(409,'Versionen kan inte återställas.')
        con.execute('''UPDATE academy_lessons SET title=?,learning_objective=?,body=?,example=?,exercise=?,video_url=?,diagram_kind=?,status=? WHERE id=?''',
            (lesson['title'],lesson['learning_objective'],lesson['body'],lesson['example'],lesson['exercise'],lesson.get('video_url',''),lesson['diagram_kind'],lesson['status'],lesson_id))
        if question:
            con.execute('''INSERT INTO academy_lesson_questions(lesson_id,question,choices_json,correct_index,explanation)
                VALUES (?,?,?,?,?) ON CONFLICT(lesson_id) DO UPDATE SET question=excluded.question,choices_json=excluded.choices_json,
                correct_index=excluded.correct_index,explanation=excluded.explanation''',
                (lesson_id,question['question'],question['choices_json'],question['correct_index'],question['explanation']))
        else:con.execute('DELETE FROM academy_lesson_questions WHERE lesson_id=?',(lesson_id,))
        new_version=_save_academy_lesson_version(con,lesson_id,admin['id'])
        academy_audit(con,admin['id'],'lesson_version_restored','academy_lesson',lesson_id,{'restored_version':version['version_number'],'new_version':new_version})
    notice(request,f'Version {version["version_number"]} har återställts som en ny version.');return go(f'/admin/academy/lessons/{lesson_id}')

@app.get('/admin/academy/examinations',response_class=HTMLResponse)
def admin_academy_examinations(request:Request):
    require_user(request,('admin',))
    with db() as con:
        exams=con.execute('''SELECT x.*,u.name AS scout_name,u.email,c.title AS course_title,r.kind,r.status AS report_status
            FROM academy_examinations x JOIN academy_enrollments e ON e.id=x.enrollment_id JOIN users u ON u.id=e.user_id
            JOIN academy_courses c ON c.id=e.course_id JOIN reports r ON r.id=x.report_id
            ORDER BY CASE x.status WHEN 'submitted' THEN 0 WHEN 'changes_requested' THEN 1 ELSE 2 END,x.id DESC''').fetchall()
    return page(request,'admin_academy_examinations.html',exams=exams)

@app.post('/admin/academy/examinations/{exam_id}/review')
async def admin_review_academy_exam(request:Request,exam_id:int,decision:str=Form(...),observation_score:int=Form(...),context_score:int=Form(...),conclusion_score:int=Form(...),usability_score:int=Form(...),ethics_score:int=Form(...),feedback:str=Form(''),critical_failure:str=Form(''),csrf:str=Form(...)):
    admin=require_user(request,('admin',));check_token(request,csrf)
    scores=(observation_score,context_score,conclusion_score,usability_score,ethics_score);caps=(25,25,20,20,10)
    if decision not in ('pass','changes','fail') or any(score<0 or score>cap for score,cap in zip(scores,caps)):raise HTTPException(400,'Ogiltig bedömning.')
    total=sum(scores);critical=critical_failure=='1'
    if decision=='pass' and (total<70 or critical):raise HTTPException(409,'Godkänt kräver minst 70 poäng och ingen kritisk brist.')
    status={'pass':'passed','changes':'changes_requested','fail':'failed'}[decision];now=datetime.now().isoformat(timespec='minutes')
    with db() as con:
        exam=con.execute('SELECT * FROM academy_examinations WHERE id=?',(exam_id,)).fetchone()
        if not exam or exam['status'] not in ('submitted','changes_requested'):raise HTTPException(409,'Examinationen kan inte bedömas nu.')
        con.execute('''UPDATE academy_examinations SET status=?,observation_score=?,context_score=?,conclusion_score=?,usability_score=?,ethics_score=?,total_score=?,critical_failure=?,feedback=?,reviewed_by=?,reviewed_at=? WHERE id=?''',(status,*scores,total,int(critical),feedback[:5000],admin['id'],now,exam_id))
        con.execute('UPDATE academy_enrollments SET status=?,completed_at=? WHERE id=?',(status,now if status=='passed' else None,exam['enrollment_id']))
        con.execute('UPDATE reports SET status=?,review_note=?,updated_at=? WHERE id=?',('approved' if status=='passed' else ('changes_requested' if status=='changes_requested' else 'submitted'),feedback[:3000],now,exam['report_id']))
        if status=='passed':
            code=f'AB-{datetime.now().year}-{secrets.token_hex(8).upper()}'
            con.execute('INSERT OR IGNORE INTO academy_certificates(enrollment_id,code,issued_at,issued_by) VALUES (?,?,?,?)',(exam['enrollment_id'],code,now,admin['id']))
        academy_audit(con,admin['id'],'examination_reviewed','academy_examination',exam_id,{'status':status,'total':total,'critical_failure':critical})
    notice(request,'Examinationen har bedömts.');return go('/admin/academy/examinations')

@app.get('/academy/certificates/{code}',response_class=HTMLResponse)
def academy_certificate(request:Request,code:str):
    with db() as con:certificate=con.execute('''SELECT cert.*,u.name,c.title AS course_title,x.total_score
        FROM academy_certificates cert JOIN academy_enrollments e ON e.id=cert.enrollment_id JOIN users u ON u.id=e.user_id
        JOIN academy_courses c ON c.id=e.course_id JOIN academy_examinations x ON x.enrollment_id=e.id AND x.status='passed'
        WHERE cert.code=? AND cert.revoked_at IS NULL ORDER BY x.id DESC LIMIT 1''',(code.upper(),)).fetchone()
    if not certificate:raise HTTPException(404)
    return page(request,'academy_certificate.html',certificate=certificate)

@app.get('/academy/certificates/{code}/pdf')
def academy_certificate_pdf(request:Request,code:str):
    with db() as con:certificate=con.execute('''SELECT cert.*,u.name,c.title AS course_title FROM academy_certificates cert
        JOIN academy_enrollments e ON e.id=cert.enrollment_id JOIN users u ON u.id=e.user_id JOIN academy_courses c ON c.id=e.course_id
        WHERE cert.code=? AND cert.revoked_at IS NULL''',(code.upper(),)).fetchone()
    if not certificate:raise HTTPException(404)
    verify_url=str(request.base_url).rstrip('/')+f'/academy/certificates/{certificate["code"]}'
    body=render_course_certificate_pdf(certificate['name'],certificate['course_title'],certificate['issued_at'],certificate['code'],verify_url)
    return StreamingResponse(BytesIO(body),media_type='application/pdf',headers={'Content-Disposition':f'attachment; filename="andrablicken-kursintyg-{certificate["code"]}.pdf"','Cache-Control':'private, no-store'})

@app.get('/api/academy/courses')
def academy_courses_api(request:Request):
    u=require_user(request,('scout','admin'))
    with db() as con:rows=con.execute('SELECT id,slug,title,summary,level,access_type,price_ore,estimated_minutes,status FROM academy_courses WHERE status<>? ORDER BY id',('archived',)).fetchall()
    return {'courses':[dict(row) for row in rows],'viewer_role':u['role']}

@app.post('/api/admin/academy/courses')
async def admin_create_course_api(request:Request):
    admin=require_user(request,('admin',));check_token(request,request.headers.get('x-csrf-token',''))
    data=await request.json();title=str(data.get('title','')).strip()[:160];slug=re.sub(r'[^a-z0-9-]+','-',str(data.get('slug','')).lower()).strip('-')[:80]
    if not title or not slug:raise HTTPException(400)
    now=datetime.now().isoformat(timespec='minutes')
    with db() as con:
        try:con.execute("INSERT INTO academy_courses(slug,title,summary,level,access_type,price_ore,estimated_minutes,status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,'draft',?,?)",(slug,title,str(data.get('summary',''))[:2000],str(data.get('level',''))[:80],'paid' if data.get('access_type')=='paid' else 'free',max(0,int(data.get('price_ore',0))),max(0,int(data.get('estimated_minutes',0))),now,now))
        except (sqlite3.IntegrityError,ValueError):raise HTTPException(409)
        course_id=con.execute('SELECT last_insert_rowid() AS id').fetchone()['id'];academy_audit(con,admin['id'],'course_created_api','academy_course',course_id)
    return JSONResponse({'id':course_id,'status':'draft'},status_code=201)

@app.patch('/api/admin/academy/courses/{course_id}')
async def admin_update_course_api(request:Request,course_id:int):
    admin=require_user(request,('admin',));check_token(request,request.headers.get('x-csrf-token',''))
    data=await request.json();allowed={'title','summary','level','access_type','price_ore','estimated_minutes','status'}
    updates={key:data[key] for key in allowed if key in data}
    if not updates:raise HTTPException(400,'Inga tillåtna fält angavs.')
    if 'access_type' in updates and updates['access_type'] not in ('free','paid'):raise HTTPException(400)
    if 'status' in updates and updates['status'] not in ('draft','published','archived'):raise HTTPException(400)
    if 'title' in updates:updates['title']=str(updates['title']).strip()[:160]
    if 'summary' in updates:updates['summary']=str(updates['summary'])[:2000]
    if 'level' in updates:updates['level']=str(updates['level'])[:80]
    for key in ('price_ore','estimated_minutes'):
        if key in updates:
            try:updates[key]=max(0,int(updates[key]))
            except (TypeError,ValueError):raise HTTPException(400)
    updates['updated_at']=datetime.now().isoformat(timespec='minutes')
    with db() as con:
        if not con.execute('SELECT 1 FROM academy_courses WHERE id=?',(course_id,)).fetchone():raise HTTPException(404)
        columns=', '.join(f'{key}=?' for key in updates)
        con.execute(f'UPDATE academy_courses SET {columns} WHERE id=?',(*updates.values(),course_id))
        if updates.get('status')=='published':
            issues=_academy_publish_issues(con,course_id)
            if issues:raise HTTPException(409,{'message':'Kursen kan inte publiceras.','issues':issues})
        academy_audit(con,admin['id'],'course_updated_api','academy_course',course_id,updates)
    return {'id':course_id,'updated':list(updates)}

@app.get('/health')
def health():return {'status':'ok','mode':ENV}
