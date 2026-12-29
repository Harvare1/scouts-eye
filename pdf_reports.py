"""Original, multi-page scouting reports for Andrablicken.
Not a reproduction of PFSA's graphics, text, or page layouts.
"""
from io import BytesIO
from pathlib import Path
import re
import json
import math
import player_layout as layout
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import landscape, A4
from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.utils import simpleSplit
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4 as PORTRAIT_A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, KeepTogether

FONT_REG = '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
FONT_BOLD = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'
if Path(FONT_REG).exists():
    pdfmetrics.registerFont(TTFont('ABReg', FONT_REG))
    pdfmetrics.registerFont(TTFont('ABBold', FONT_BOLD))
    REG, BOLD = 'ABReg', 'ABBold'
else:
    REG, BOLD = 'Helvetica', 'Helvetica-Bold'

# Embed the same Unicode fonts in player reports on Windows and in Docker.
for face,filename in (('PlayerText','DejaVuSans.ttf'),('PlayerBold','DejaVuSans-Bold.ttf')):
    pdfmetrics.registerFont(TTFont(face, str(Path(__file__).parent/'fonts'/filename)))

DARK = HexColor('#101713'); DEEP=HexColor('#19271C'); LIME=HexColor('#d7f179')
WHITE=HexColor('#F7F8F3'); INK=HexColor('#152118'); GREY=HexColor('#667569')
LINE=HexColor('#D8E0D5'); PALE=HexColor('#F2F5EF')
PAGE_W,PAGE_H=landscape(A4)
PITCH_LENGTH_TO_WIDTH=105/68

PLAYER_FIELDS = [
 ('scout_name','Scout'), ('player_name','Spelare'),('team','Lag'),('opponent','Motståndare'),
 ('match_date','Matchdatum'),('competition','Serie/tävling'),('position','Position'),('minutes','Observerade minuter'),
 ('result','Resultat'),('venue','Arena'),('source','Videolänk / observationsmetod'),
 ('game_context','Matchbild / sammanhang'),('starting_eleven','Laguppställning och byten'),
 ('shape','Formation / roll i laget'),('in_possession','Roll med boll'),('out_possession','Roll utan boll'),
 ('technical','Teknisk analys'),('tactical','Taktisk analys'),('physical','Fysiska egenskaper'),
 ('mental','Beslutsfattande och mentala egenskaper'), ('strengths','Tydliga styrkor'),
 ('weaknesses','Utvecklingsområden / risker'),('events','Konkreta matchsituationer + minut'),
 ('rating','Samlad bedömning (1–5)'),('potential','Potential / roll på högre nivå'),
 ('club_fit','Hur spelaren passar laget som scoutingen görs för'),
 ('recommendation','Rekommendation och nästa steg'),('confidence','Säkerhet i bedömningen / mer underlag')
]
OPP_FIELDS = [
 ('scout_name','Scout'),('team','Motståndarlag'),('opponent','Observerad motpart'),
 ('competition','Serie/tävling'),('match_date','Matchdatum'),('result','Resultat'),('venue','Arena'),('source','Videolänk / observationsmetod'),
 ('game_context','Matchbild med exakta minuter'),('starting_eleven','Startelva, roller och byten'),
 ('starting_shape','Utgångsformation'),('build_up_shape','Uppspelsformation'),('established_shape','Etableringsformation'),
 ('shape','Formation / grundstruktur'),('recent_form','3 senaste matchresultaten'),
 ('before_substitution','Matchbild före byte'),('after_substitution','Matchbild efter byte'),
 ('in_possession','Uppspelsmönster'),('out_possession','Försvarsorganisation'),
 ('high_press','Presspel och triggers'),('low_block','Lågt och medelhögt försvar'),('transitions_attack','Offensiva omställningar'),
 ('transitions_defense','Defensiva omställningar'),('key_players','Nyckelspelare och matchups'),('bench','Bänk / alternativ'),
 ('set_attacking','Offensiva fasta situationer'),('set_defending','Defensiva fasta situationer'),
 ('corners','Hörnor och varianter'), ('free_kicks','Frisparkar / inkast'),('attack_shape','Anfallsorganisation / ytor'),
 ('defend_shape','Försvarsorganisation / ytor'),('strengths','Motståndarens styrkor'),('weaknesses','Motståndarens svagheter'),
 ('observations','Konkreta matchsituationer med exakt minut'), ('recommendation','Matchplan / rekommendationer'),
 ('summary','Slutsats och tre viktigaste insikterna'),('limitations','Osäkerheter / observationsbegränsningar')
]

REPORT_SPECS = {
 'player': {'title':'SPELARRAPPORT','subtitle':'Individuell observation och spelarbedömning','pages':[
 ('MATCH & SPELARPROFIL',[('Spelare och lag','player_name','team','opponent'),('Matchinformation','match_date','competition','result','venue'),('Uppdrag och källa','scout_name','position','minutes','source')]),
 ('MATCHKONTEXT OCH LAGUPPSTÄLLNING',[('Matchbild och observation','game_context'),('Laguppställning, byten och matchhändelser','starting_eleven')]),
 ('FORMATION OCH POSITION',[('Formation och spelarens position','shape'),('Roll och uppgifter med boll','in_possession'),('Roll och uppgifter utan boll','out_possession')]),
 ('TEKNISKA EGENSKAPER',[('Första touch, passningar, mottagning, avslut','technical'),('Matchhändelser som stöder bedömningen','events')]),
 ('TAKTISKA EGENSKAPER',[('Positionering, speluppfattning, beslut och tajming','tactical'),('Särskilda styrkor som observerats','strengths')]),
 ('FYSIK OCH MENTALITET',[('Acceleration, snabbhet, löpförmåga och duellspel','physical'),('Arbetsinsats, koncentration, beslutsfattande','mental'),('Utvecklingsområden','weaknesses')]),
 ('SAMMANFATTNING & REKOMMENDATION',[('Samlad bedömning (1–5)','rating'),('Bedömd potential och möjlig roll','potential'),('Passform i laget som scoutingen görs för','club_fit'),('Rekommendation till klubb och nästa observation','recommendation'),('Bedömningens säkerhet','confidence')]),
 ]},
 'opposition': {'title':'MOTSTÅNDARRAPPORT','subtitle':'Matchanalys, spelmodell och matchplan','pages':[
 ('MATCHINFORMATION',[('Lag, tävling och match','team','opponent','competition','match_date','result','venue'),('Scout och videokälla','scout_name','source')]),
 ('MATCHBILD & LAGUPPSTÄLLNING',[('Sammanfattning av matchbilden med exakta minuter','game_context'),('Laguppställning och formationer','starting_eleven','starting_shape','build_up_shape','established_shape'),('Viktiga händelser – en situation per punkt med exakt minut','observations')]),
 ('LAGUPPSTÄLLNING & BYTEN',[('Startelva, byten och roller','starting_eleven'),('Matchbild före första betydande byte','before_substitution'),('Matchbild efter första betydande byte','after_substitution')]),
 ('FORMATION & FORM',[('Utgångsformation','starting_shape'),('Grundstruktur och formationsförändringar','shape'),('3 senaste matchresultaten','recent_form'),('Viktig information','strengths')]),
 ('FORMATION ÖVER MATCHENS FASER',[('Uppspelsformation','build_up_shape'),('Etableringsformation','established_shape'),('Förändringar efter byten','bench')]),
 ('SPELARANALYS: STARTELVA',[('Nyckelspelare, nummer, roll och beteenden','key_players'),('Dynamik och relationer i lagdelarna','observations')]),
 ('SPELARANALYS: BÄNK & ALTERNATIV',[('Avbytare, alternativa uppställningar','bench'),('Risker och möjligheter vid byten','weaknesses')]),
 ('FASTA SITUATIONER: ANFALL',[('Offensiva hörnor och frisparkar','set_attacking'),('Hörnvarianter och löpvägar','corners')]),
 ('FASTA SITUATIONER: FÖRSVAR',[('Markering, zon, andra bollar','set_defending'),('Frisparkar och inkast','free_kicks')]),
 ('FÖRSVARSORGANISATION',[('Presshöjd, linjer och avstånd','defend_shape'),('Försvarsprinciper utan boll','out_possession'),('Utlösande pressignaler','high_press'),('Lågt och medelhögt block','low_block')]),
 ('ANFALLSORGANISATION',[('Uppspel, progression och överbelastningar','attack_shape'),('Mönster och prioriterade ytor','in_possession')]),
 ('OMSTÄLLNINGSSPEL',[('Offensiva omställningar','transitions_attack'),('Defensiva omställningar','transitions_defense'),('Press och återerövring','high_press')]),
 ('STYRKOR OCH SÅRBARHETER',[('Övergripande styrkor','strengths'),('Så kan motståndaren angripas','weaknesses'),('Matchbild / balans','game_context')]),
 ('MATCHPLAN & CHECKLISTA',[('Offensiva principer mot motståndaren','recommendation'),('Hur pressar och försvarar de?','high_press'),('Vilka ytor lämnar de?','weaknesses'),('Fasta situationer att förbereda','set_defending')]),
 ('SLUTSATS',[('Tre viktigaste slutsatserna','summary'),('Rekommendationer och prioriteringar','recommendation'),('Begränsningar / behov av fler observationer','limitations')]),
 ]}
}

def _safe(v):
    return str(v or '').replace('\r',' ').strip()

def _brand(c, title, page_no, total, footer='INTERN SCOUTINGRAPPORT'):
    c.setFillColor(WHITE); c.rect(0,0,PAGE_W,PAGE_H,fill=1,stroke=0)
    c.setFillColor(DARK); c.rect(0,PAGE_H-68,PAGE_W,68,fill=1,stroke=0)
    c.setStrokeColor(LIME); c.setLineWidth(1.4);c.line(35,PAGE_H-68,PAGE_W-35,PAGE_H-68)
    c.setStrokeColor(LIME); c.circle(53,PAGE_H-32,16,stroke=1,fill=0)
    c.setFillColor(LIME); c.setFont(BOLD,17);c.drawCentredString(53,PAGE_H-38,'A')
    c.setFillColor(WHITE);c.setFont(BOLD,14);c.drawString(83,PAGE_H-33,'ANDRABLICKEN')
    c.setFont(REG,6.5);c.setFillColor(HexColor('#B3C0B1'));c.drawString(84,PAGE_H-47,'SCOUTING NETWORK')
    c.setFont(BOLD,11);c.setFillColor(WHITE);c.drawRightString(PAGE_W-36,PAGE_H-39,title)
    c.setStrokeColor(LINE);c.line(35,35,PAGE_W-35,35)
    c.setFont(REG,7.7);c.setFillColor(GREY);c.drawString(35,23,'ANDRABLICKEN  /  '+footer)
    c.drawRightString(PAGE_W-36,23,f'{page_no:02d} / {total:02d}')

def _cover(c, spec, report_kind, data, total=None):
    c.setFillColor(DARK);c.rect(0,0,PAGE_W,PAGE_H,fill=1,stroke=0)
    # Faint pitch marking, drawn with shapes not third-party graphics.
    pitch_h=405
    pitch_w=pitch_h/PITCH_LENGTH_TO_WIDTH
    pitch_x=PAGE_W-210-pitch_w/2
    pitch_y=90
    c.setStrokeColor(HexColor('#2B4934'));c.setLineWidth(1.5)
    c.rect(pitch_x,pitch_y,pitch_w,pitch_h,fill=0,stroke=1)
    c.line(pitch_x,pitch_y+pitch_h/2,pitch_x+pitch_w,pitch_y+pitch_h/2)
    c.circle(pitch_x+pitch_w/2,pitch_y+pitch_h/2,43,fill=0,stroke=1)
    penalty_w=pitch_w*.61;penalty_h=pitch_h*.16;penalty_x=pitch_x+(pitch_w-penalty_w)/2
    c.rect(penalty_x,pitch_y,penalty_w,penalty_h,fill=0,stroke=1)
    c.rect(penalty_x,pitch_y+pitch_h-penalty_h,penalty_w,penalty_h,fill=0,stroke=1)
    c.setStrokeColor(LIME);c.setLineWidth(1.8);c.circle(58,PAGE_H-57,24,stroke=1,fill=0)
    c.setFillColor(LIME);c.setFont(BOLD,24);c.drawCentredString(58,PAGE_H-65,'A')
    c.setFillColor(WHITE);c.setFont(BOLD,22);c.drawString(96,PAGE_H-55,'ANDRABLICKEN')
    c.setFont(REG,9);c.setFillColor(HexColor('#C0CCBC'));c.drawString(98,PAGE_H-73,'SCOUTING NETWORK')
    c.setFillColor(LIME);c.rect(48,PAGE_H-178,56,6,fill=1,stroke=0)
    c.setFont(BOLD,41);c.setFillColor(WHITE)
    c.drawString(48,PAGE_H-243,spec['title'])
    c.setFont(REG,13);c.drawString(48,PAGE_H-271,spec['subtitle'])
    if report_kind=='player':
        english=spec['english']
        name=_safe(data.get('player_name'))
        lines=list(layout.wrap(name,'PlayerBold',19,425))
        if len(lines)<=3:
            c.setFillColor(LIME);c.setFont('PlayerBold',19)
            for i,line in enumerate(lines):c.drawString(48,215-i*24,line)
        c.setFillColor(HexColor('#B3C0B1'));c.setFont(REG,10)
        c.drawString(48,51,'Confidential scouting material' if english else 'Konfidentiellt scoutingmaterial')
        c.drawRightString(PAGE_W-48,51,f'01 / {total:02d}')
        return
    c.setFillColor(LIME);c.setFont(BOLD,11)
    c.drawString(48,108,'SVENSK MALL  /  VERSION 1.0')
    c.setFont(REG,10);c.setFillColor(HexColor('#B3C0B1'))
    name=_safe(data.get('player_name') or data.get('team'))
    if name:c.drawString(48,85,'Objekt: '+name[:55])
    c.drawString(48,51,'Konfidentiellt arbetsmaterial · Egen rapportstruktur')

def _field_block(c,x,top,w,h,title,keys,data,overflow,report_kind):
    y=top-h
    c.setFillColor(PALE);c.roundRect(x,y,w,h,5,stroke=0,fill=1)
    c.setFillColor(DEEP);c.roundRect(x,y+h-28,w,28,5,stroke=0,fill=1)
    c.rect(x,y+h-28,w,14,fill=1,stroke=0)
    c.setFillColor(LIME);c.rect(x+12,y+h-18,18,3,fill=1,stroke=0)
    c.setFillColor(WHITE);c.setFont(BOLD,9.4);c.drawString(x+37,y+h-19,title.upper()[:95])
    cy=y+h-44
    keys=list(keys)
    font_size=8.8
    row_h=(h-42)/max(1,len(keys))
    for idx,key in enumerate(keys):
        label=dict(PLAYER_FIELDS if report_kind=='player' else OPP_FIELDS).get(key,key)
        v=_safe(data.get(key))
        if len(keys)>1:
            # Fixed-height labelled rows, so a long field cannot overlap the next one.
            label_x=x+13; value_x=x+190; value_w=w-205
            c.setFont(BOLD,8.1);c.setFillColor(GREY)
            c.drawString(label_x,cy,label[:33])
            text_top=cy
            min_next=cy-row_h
            max_lines=max(1,int((row_h-6)/11))
            if v:
                lines=[]
                for para in v.split('\n'):
                    lines.extend(simpleSplit(para,REG,font_size,value_w) or [''])
                if len(lines)>max_lines:
                    overflow.append((title,label,v))
                    lines=lines[:max_lines]
                    if max_lines>1:lines[-1]='[Forts. i bilaga]'
                c.setFont(REG,font_size);c.setFillColor(INK)
                for z,line in enumerate(lines):
                    if text_top-z*11>min_next+1:c.drawString(value_x,text_top-z*11,line[:145])
            else:
                c.setStrokeColor(LINE);c.setLineWidth(.75)
                c.line(value_x,cy-4,x+w-13,cy-4)
            cy-=row_h
        else:
            c.setFont(BOLD,8.2);c.setFillColor(GREY);c.drawString(x+13,cy,label[:100])
            cy-=19
            available=cy-y-16
            max_lines=max(1,int(available/12))
            if v:
                lines=[]
                for para in v.split('\n'):
                    lines.extend(simpleSplit(para,REG,font_size,w-30) or [''])
                if len(lines)>max_lines:
                    overflow.append((title,label,v))
                    lines=lines[:max_lines]
                    if max_lines>1:lines[-1]='[Fortsättning i bilaga]'
                c.setFillColor(INK);c.setFont(REG,font_size)
                for z,line in enumerate(lines):c.drawString(x+13,cy-z*12,line[:160])
            else:
                c.setStrokeColor(LINE);c.setLineWidth(.75)
                for z in range(max_lines):
                    ly=cy-4-z*21
                    if ly>y+12:c.line(x+13,ly,x+w-13,ly)

def _pitch_geometry(x,y,w,h):
    """Fit a 105 x 68 pitch inside the available area without distortion."""
    margin=18
    caption_space=17
    max_pw=max(1,w-2*margin)
    max_ph=max(1,h-2*margin-caption_space)
    pw=min(max_pw,max_ph*PITCH_LENGTH_TO_WIDTH)
    ph=pw/PITCH_LENGTH_TO_WIDTH
    frame_w=pw+2*margin
    frame_h=ph+2*margin+caption_space
    frame_x=x+(w-frame_w)/2
    frame_y=y+(h-frame_h)/2
    return frame_x,frame_y,frame_w,frame_h,frame_x+margin,frame_y+margin+caption_space,pw,ph

def _marker_number(marker,team_counts):
    team='b' if marker.get('team')=='b' else 'a'
    try:number=int(marker.get('number',0))
    except (TypeError,ValueError):number=0
    if number<1:
        team_counts[team]+=1
        number=team_counts[team]
    else:team_counts[team]=max(team_counts[team],number)
    return number

def _pitch(c,x,y,w,h,markers=None,arrows=None,caption='TACTICAL BOARD  /  MARKERA POSITIONER OCH RÖRELSER',marker_radius=8):
    """Original football diagram, ready for pen annotation or digital player markers."""
    frame_x,frame_y,frame_w,frame_h,px,py,pw,ph=_pitch_geometry(x,y,w,h)
    c.setFillColor(HexColor('#E5EDE4'))
    c.roundRect(frame_x,frame_y,frame_w,frame_h,6,stroke=0,fill=1)
    c.setFillColor(HexColor('#D5E5D5'));c.rect(px,py,pw,ph,stroke=0,fill=1)
    c.setFillColor(HexColor('#CAE1CC'))
    for i in range(0,6,2):c.rect(px+(i/6)*pw,py,pw/6,ph,fill=1,stroke=0)
    c.setLineWidth(1);c.setStrokeColor(HexColor('#8BB28D'))
    c.rect(px,py,pw,ph,fill=0,stroke=1)
    c.line(px+pw/2,py,px+pw/2,py+ph)
    c.circle(px+pw/2,py+ph/2,min(33,ph*.12),fill=0,stroke=1)
    c.rect(px,py+ph*.26,pw*.16,ph*.48,fill=0,stroke=1)
    c.rect(px+pw*.84,py+ph*.26,pw*.16,ph*.48,fill=0,stroke=1)
    c.rect(px,py+ph*.38,pw*.07,ph*.24,fill=0,stroke=1)
    c.rect(px+pw*.93,py+ph*.38,pw*.07,ph*.24,fill=0,stroke=1)
    c.setFillColor(GREY);c.setFont(REG,7)
    c.drawString(px,frame_y+8,caption)
    for arrow in (arrows or [])[:40]:
        try:
            x1=max(0,min(1,float(arrow.get('x1',0.5))));y1=max(0,min(1,float(arrow.get('y1',0.5))))
            x2=max(0,min(1,float(arrow.get('x2',0.5))));y2=max(0,min(1,float(arrow.get('y2',0.5))))
            sx=px+x1*pw;sy=py+(1-y1)*ph;ex=px+x2*pw;ey=py+(1-y2)*ph
            color=HexColor('#78951E') if arrow.get('team')=='a' else DARK
            c.setStrokeColor(color);c.setFillColor(color);c.setLineWidth(2.4)
            c.line(sx,sy,ex,ey)
            angle=math.atan2(ey-sy,ex-sx);head=9
            left=(ex-head*math.cos(angle-.55),ey-head*math.sin(angle-.55))
            right=(ex-head*math.cos(angle+.55),ey-head*math.sin(angle+.55))
            path=c.beginPath();path.moveTo(ex,ey);path.lineTo(*left);path.lineTo(*right);path.close()
            c.drawPath(path,stroke=0,fill=1)
        except (TypeError,ValueError):continue
    team_counts={'a':0,'b':0}
    for marker in (markers or [])[:30]:
        try:
            mx=max(0,min(1,float(marker.get('x',0.5))))
            my=max(0,min(1,float(marker.get('y',0.5))))
            team=marker.get('team','a')
            cx=px+mx*pw;cy=py+(1-my)*ph
            c.setFillColor(LIME if team=='a' else DARK)
            c.setStrokeColor(DARK if team=='a' else LIME)
            c.circle(cx,cy,marker_radius,fill=1,stroke=1)
            c.setFillColor(DARK if team=='a' else WHITE)
            number=_marker_number(marker,team_counts)
            c.setFont(BOLD,6.6);c.drawCentredString(cx,cy-2.6,str(number))
        except Exception:continue

def _chapter_tactics(data,chapter_key,title):
    """Return one chapter board while keeping legacy single-board reports readable."""
    raw=data.get('tactics','')
    try:tactics=json.loads(raw) if isinstance(raw,str) else raw
    except (ValueError,TypeError):tactics={}
    if isinstance(tactics,dict):
        board=tactics.get(chapter_key,{})
        if isinstance(board,dict):
            markers=board.get('markers',[]);arrows=board.get('arrows',[])
            return (markers if isinstance(markers,list) else [],arrows if isinstance(arrows,list) else [])
        return [],[]
    legacy_diagrams={'FORMATION OCH POSITION','FORMATION & FORM','FORMATION ÖVER MATCHENS FASER',
        'FASTA SITUATIONER: ANFALL','FASTA SITUATIONER: FÖRSVAR',
        'FÖRSVARSORGANISATION','ANFALLSORGANISATION','OMSTÄLLNINGSSPEL'}
    return (tactics,[]) if isinstance(tactics,list) and title in legacy_diagrams else ([],[])

def _inner(c, spec, index, total, page, data,overflow,report_kind,chapter_key):
    title,groups = page
    _brand(c,spec['title'],index,total)
    c.setFillColor(INK);c.setFont(BOLD,20);c.drawString(36,PAGE_H-105,title)
    c.setStrokeColor(LIME);c.setLineWidth(3);c.line(36,PAGE_H-115,156,PAGE_H-115)
    area_top=PAGE_H-135
    usable=area_top-53
    padding=13
    n=len(groups)
    weights=[1]*n
    if n==2: weights=[1.15,1]
    elif n==3: weights=[.9,1.1,1]
    elif n==4: weights=[1,1,1,1]
    markers,arrows=_chapter_tactics(data,chapter_key,title)
    if markers or arrows:
        pitch_w=356
        _pitch(c,36,53,pitch_w,usable,markers,arrows)
        field_x=36+pitch_w+15
        field_w=PAGE_W-36-field_x
    else:field_x=36;field_w=PAGE_W-72
    available=usable-padding*(n-1)
    heights=[available*w/sum(weights) for w in weights]
    yy=area_top
    for (block_title,*keys),h in zip(groups,heights):
        _field_block(c,field_x,yy,field_w,h,block_title,keys,data,overflow,report_kind)
        yy-=h+padding

def _append_fulltext(c,spec,items,total):
    """Add complete field content when a PDF summary box is too small.

    Nothing is silently lost: long narratives continue on extra pages.
    """
    page_no=total
    def start_page():
        nonlocal page_no
        page_no+=1
        _brand(c,spec['title']+' / BILAGA',page_no,page_no)
        c.setFillColor(INK);c.setFont(BOLD,20)
        c.drawString(36,PAGE_H-110,'KOMPLETTERANDE RAPPORTTEXT')
        c.setStrokeColor(LIME);c.setLineWidth(3);c.line(36,PAGE_H-121,200,PAGE_H-121)
        return PAGE_H-158
    y=None
    for title,label,v in items:
        if y is None:y=start_page()
        if y<100:
            c.showPage();y=start_page()
        c.setFillColor(DEEP);c.setFont(BOLD,9);c.drawString(40,y,title[:100].upper());y-=19
        c.setFillColor(GREY);c.setFont(BOLD,8.5);c.drawString(40,y,label[:100]);y-=17
        for paragraph in v.split('\n'):
            lines=simpleSplit(paragraph,REG,9.4,PAGE_W-83) or ['']
            for line in lines:
                if y<60:
                    c.showPage();y=start_page()
                c.setFillColor(INK);c.setFont(REG,9.4);c.drawString(40,y,line);y-=14
            y-=5
        y-=15
    if y is not None:c.showPage()

def _player_block(c,block,x,top,width,size,leading,extra):
    size=block.text_size or size
    height=layout.BLOCK_OVERHEAD-10+len(block.rows)*leading+extra
    c.setFillColor(PALE)
    c.roundRect(x,top-height,width,height,5,fill=1,stroke=0)
    c.setFillColor(DEEP)
    c.roundRect(x,top-25,width,25,5,fill=1,stroke=0)
    c.rect(x,top-25,width,12,fill=1,stroke=0)
    c.setFillColor(LIME);c.rect(x+13,top-14,15,3,fill=1,stroke=0)
    c.setFillColor(WHITE)
    title_size=min(10.5,(width-48)/pdfmetrics.stringWidth(block.title,'PlayerBold',1))
    c.setFont('PlayerBold',title_size);c.drawString(x+36,top-16,block.title)
    c.setStrokeColor(LINE);c.setLineWidth(.7)
    if block.style=='teams':
        c.line(x+width/2,top-30,x+width/2,top-height+5)
    step=leading+extra/len(block.rows)
    for i,(left,right) in enumerate(block.rows):
        y=top-30-(i+.5)*step-size*.32
        if block.style=='profile':
            c.setFillColor(GREY)
            c.setFont('PlayerBold',min(9,154/max(1,pdfmetrics.stringWidth(left,'PlayerBold',1))))
            c.drawString(x+13,y,left)
            start=x+180
            if left and i:c.line(x+13,y+step*.8,x+width-13,y+step*.8)
            text=right
        else:
            start=x+13
            text=left
        c.setFillColor(INK);c.setFont('PlayerText',size)
        if i==block.team_row:
            longest=max(pdfmetrics.stringWidth(s,'PlayerBold',1) for s in (left,right))
            c.setFont('PlayerBold',min(size,(width/2-24)/max(1,longest)))
        if text:c.drawString(start,y,text)
        if block.style=='teams' and right:c.drawString(x+width/2+11,y,right)
        if not text and not right:
            if block.style=='profile':
                c.line(start,y-3,x+width-13,y-3)
            else:
                baseline=top-46
                while baseline>top-height+7:
                    c.line(start,baseline,x+width-13,baseline)
                    baseline-=20
    return top-height-10


def _player_pdf(c,data,blank,english):
    spec=dict(REPORT_SPECS['player'],english=english)
    if english:
        spec.update(title='Player Report',subtitle='Individual observation and player assessment')
    footer='INTERNAL SCOUTING REPORT' if english else 'INTERN SCOUTINGRAPPORT'
    caption='Tactical board  /  Positions and movements' if english else 'Taktiktavla  /  Positioner och rörelser'
    top=PAGE_H-71
    height=top-44
    width=PAGE_W-2*layout.MARGIN
    pages=layout.plan(spec,data,PLAYER_FIELDS,_chapter_tactics,'PlayerText',width,height,english,blank)
    total=1+len(pages)
    c.setTitle('Andrablicken - '+('Player Report' if english else 'Spelarrapport'))
    _cover(c,spec,'player',data,total)
    c.showPage()
    for number,chapters in enumerate(pages,2):
        _brand(c,spec['title'],number,total,footer)
        y=top
        spare=height-sum(ch.height for ch in chapters)
        count=sum(len(ch.blocks) for ch in chapters)
        for ch in chapters:
            c.setFillColor(INK);c.setFont('PlayerBold',19)
            c.drawString(layout.MARGIN,y-30,ch.title)
            c.setStrokeColor(LIME);c.setLineWidth(3)
            c.line(layout.MARGIN,y-39,156,y-39)
            y-=layout.TITLE_HEIGHT
            x=layout.MARGIN
            if ch.stacked:
                y-=layout.STACK_HEIGHT
                _pitch(c,x,y+10,width,layout.STACK_HEIGHT-10,*ch.board,caption=caption)
            elif ch.board:
                board_width=layout.BOARD_WIDTH if ch.blocks else width
                _pitch(c,x,44,board_width,y-44,*ch.board,caption=caption,
                       marker_radius=6 if board_width==layout.BOARD_WIDTH else 8)
                x+=board_width+layout.GUTTER
            for block in ch.blocks:
                extra=min(spare/count, (110 if blank else 4*len(block.rows)))
                y=_player_block(c,block,x,y,ch.width,ch.size,ch.leading,extra)
        c.showPage()


def render_pdf(kind='player',data=None,language=None):
    if kind not in REPORT_SPECS:raise ValueError('Unknown report kind')
    blank=data is None
    data=data or {}
    spec=REPORT_SPECS[kind]
    buf=BytesIO();c=canvas.Canvas(buf,pagesize=landscape(A4),pageCompression=1)
    c.setTitle('Andrablicken - '+spec['title'].title())
    c.setAuthor('Andrablicken Scouting Network')
    if kind=='player':
        language=language or data.get('pdf_language','sv')
        _player_pdf(c,data,blank,language=='en')
        c.save()
        return buf.getvalue()
    total=len(spec['pages'])+1
    overflow=[]
    _cover(c,spec,kind,data);c.showPage()
    for idx,page in enumerate(spec['pages'],start=2):
        _inner(c,spec,idx,total,page,data,overflow,kind,f'chapter_{idx-1:02d}');c.showPage()
    if overflow:
        # Preserve first occurrence for values that appear in multiple summaries.
        seen=set();unique=[]
        for title,label,value in overflow:
            marker=(label,value)
            if marker not in seen:seen.add(marker);unique.append((title,label,value))
        _append_fulltext(c,spec,unique,total)
    c.save();buf.seek(0)
    return buf.getvalue()

def render_scout_profile_pdf(data,verified_assignments=None,verified_reports=None):
    """Export a scout CV while keeping self-reported and verified claims explicit."""
    verified_assignments=verified_assignments or []
    verified_reports=verified_reports or []
    buf=BytesIO()
    doc=SimpleDocTemplate(buf,pagesize=PORTRAIT_A4,rightMargin=18*mm,leftMargin=18*mm,topMargin=18*mm,bottomMargin=18*mm,
        title=f'Andrablicken scoutprofil - {_safe(data.get("name"))}',author='Andrablicken Scouting Network')
    styles=getSampleStyleSheet()
    base=ParagraphStyle('ProfileBase',parent=styles['BodyText'],fontName=REG,fontSize=9.5,leading=14,textColor=INK,spaceAfter=8)
    title=ParagraphStyle('ProfileTitle',parent=base,fontName=BOLD,fontSize=25,leading=29,textColor=DARK,spaceAfter=4)
    subtitle=ParagraphStyle('ProfileSubtitle',parent=base,fontSize=11,textColor=GREY,spaceAfter=14)
    heading=ParagraphStyle('ProfileHeading',parent=base,fontName=BOLD,fontSize=14,leading=18,textColor=DARK,spaceBefore=12,spaceAfter=7)
    label_self=ParagraphStyle('SelfLabel',parent=base,fontName=BOLD,fontSize=7.5,leading=10,textColor=HexColor('#6A704A'),spaceAfter=4)
    label_verified=ParagraphStyle('VerifiedLabel',parent=label_self,textColor=HexColor('#355B36'))
    small=ParagraphStyle('ProfileSmall',parent=base,fontSize=8,leading=11,textColor=GREY)
    def esc(value):
        return (_safe(value).replace('&','&amp;').replace('<','&lt;').replace('>','&gt;').replace('\n','<br/>'))
    def section(label,text):
        return KeepTogether([Paragraph('SJÄLVUPPGIVET',label_self),Paragraph(label,heading),Paragraph(esc(text) or 'Inte angivet.',base)])
    def footer(canvas_obj,document):
        canvas_obj.saveState();canvas_obj.setFillColor(DARK);canvas_obj.rect(0,PORTRAIT_A4[1]-15*mm,PORTRAIT_A4[0],15*mm,fill=1,stroke=0)
        canvas_obj.setFillColor(LIME);canvas_obj.setFont(BOLD,11);canvas_obj.drawString(18*mm,PORTRAIT_A4[1]-10*mm,'ANDRABLICKEN  /  SCOUTPROFIL')
        canvas_obj.setFillColor(GREY);canvas_obj.setFont(REG,7);canvas_obj.drawString(18*mm,9*mm,'Självuppgivna uppgifter är inte verifierade av Andrablicken.')
        canvas_obj.drawRightString(PORTRAIT_A4[0]-18*mm,9*mm,f'Sida {document.page}');canvas_obj.restoreState()
    availability={'open':'Tillgänglig för uppdrag','limited':'Begränsad tillgänglighet','unavailable':'Inte tillgänglig just nu'}.get(data.get('availability'),'Tillgänglig för uppdrag')
    story=[Spacer(1,4*mm),Paragraph(esc(data.get('name')) or 'Scoutprofil',title),
        Paragraph(esc(data.get('headline')) or 'Fotbollsscout i Andrablicken',subtitle)]
    facts=[[Paragraph('<b>Tillgänglighet</b><br/>'+esc(availability),base),Paragraph('<b>Erfarenhet</b><br/>'+esc(data.get('years_experience',0))+' år (självuppgivet)',base)],
           [Paragraph('<b>Ort / område</b><br/>'+esc(data.get('location') or 'Inte angivet'),base),Paragraph('<b>Verifierad historik</b><br/>'+str(len(verified_assignments))+' uppdrag · '+str(len(verified_reports))+' rapporter',base)]]
    table=Table(facts,colWidths=[82*mm,82*mm]);table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),PALE),('BOX',(0,0),(-1,-1),.6,LINE),('INNERGRID',(0,0),(-1,-1),.4,LINE),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),9),('RIGHTPADDING',(0,0),(-1,-1),9),('TOPPADDING',(0,0),(-1,-1),7),('BOTTOMPADDING',(0,0),(-1,-1),7)]));story.extend([table,Spacer(1,5*mm)])
    story.extend([section('Profil och fotbollsbakgrund',data.get('bio')),section('Erfarenhet',data.get('experience')),section('Meriter',data.get('merits')),section('Kompetenser',data.get('competencies')),section('Språk',data.get('languages')),section('Tillgänglighetsnotering',data.get('availability_note'))])
    story.extend([PageBreak(),Paragraph('VERIFIERAT AV ANDRABLICKEN',label_verified),Paragraph('Godkända uppdrag',heading),Paragraph('Posterna skapas automatiskt när en Andrablicken-administratör godkänner en rapport.',small)])
    if verified_assignments:
        rows=[[Paragraph('<b>Uppdrag</b>',small),Paragraph('<b>Klubb / match</b>',small),Paragraph('<b>Rapporter</b>',small)]]
        for item in verified_assignments:
            rows.append([Paragraph(esc(item.get('title')),base),Paragraph(esc(item.get('club_name'))+'<br/>'+esc(item.get('fixture')),small),Paragraph(str(item.get('report_count',0)),base)])
        t=Table(rows,colWidths=[61*mm,88*mm,18*mm],repeatRows=1);t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),DEEP),('TEXTCOLOR',(0,0),(-1,0),WHITE),('GRID',(0,0),(-1,-1),.5,LINE),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),7),('RIGHTPADDING',(0,0),(-1,-1),7),('TOPPADDING',(0,0),(-1,-1),6),('BOTTOMPADDING',(0,0),(-1,-1),6)]));story.append(t)
    else:story.append(Paragraph('Inga verifierade uppdrag ännu.',base))
    story.extend([Paragraph('Godkända rapporter',heading)])
    if verified_reports:
        rows=[[Paragraph('<b>Rapport</b>',small),Paragraph('<b>Uppdrag</b>',small),Paragraph('<b>Godkänd</b>',small)]]
        for item in verified_reports:
            kind='Spelarrapport' if item.get('kind')=='player' else 'Motståndarrapport'
            rows.append([Paragraph(kind,base),Paragraph(esc(item.get('title'))+'<br/>'+esc(item.get('club_name')),small),Paragraph(esc(str(item.get('updated_at',''))[:10]),small)])
        t=Table(rows,colWidths=[45*mm,92*mm,30*mm],repeatRows=1);t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),DEEP),('TEXTCOLOR',(0,0),(-1,0),WHITE),('GRID',(0,0),(-1,-1),.5,LINE),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),7),('RIGHTPADDING',(0,0),(-1,-1),7),('TOPPADDING',(0,0),(-1,-1),6),('BOTTOMPADDING',(0,0),(-1,-1),6)]));story.append(t)
    else:story.append(Paragraph('Inga verifierade rapporter ännu.',base))
    doc.build(story,onFirstPage=footer,onLaterPages=footer)
    return buf.getvalue()

def render_course_certificate_pdf(name,course_title,issued_at,code,verification_url):
    """Create an original Andrablicken course certificate with a public verification code."""
    buf=BytesIO();c=canvas.Canvas(buf,pagesize=landscape(A4),pageCompression=1)
    c.setTitle(f'Andrablicken kursintyg - {_safe(name)}');c.setAuthor('Andrablicken Academy')
    c.setFillColor(DARK);c.rect(0,0,PAGE_W,PAGE_H,fill=1,stroke=0)
    c.setStrokeColor(LIME);c.setLineWidth(2);c.rect(24,24,PAGE_W-48,PAGE_H-48,fill=0,stroke=1)
    c.setStrokeColor(HexColor('#47634D'));c.setLineWidth(1);c.rect(34,34,PAGE_W-68,PAGE_H-68,fill=0,stroke=1)
    c.setFillColor(LIME);c.setFont(BOLD,18);c.drawCentredString(PAGE_W/2,PAGE_H-78,'ANDRABLICKEN ACADEMY')
    c.setFillColor(WHITE);c.setFont(BOLD,34);c.drawCentredString(PAGE_W/2,PAGE_H-145,'KURSINTYG')
    c.setFillColor(HexColor('#B8C7B5'));c.setFont(REG,12);c.drawCentredString(PAGE_W/2,PAGE_H-185,'Detta intyg bekräftar att')
    c.setFillColor(LIME);c.setFont(BOLD,25);c.drawCentredString(PAGE_W/2,PAGE_H-225,_safe(name)[:70])
    c.setFillColor(WHITE);c.setFont(REG,12);c.drawCentredString(PAGE_W/2,PAGE_H-260,'har genomfört kunskapstest och godkänd manuell praktisk examination i')
    c.setFont(BOLD,20);c.drawCentredString(PAGE_W/2,PAGE_H-300,_safe(course_title)[:85])
    c.setFillColor(HexColor('#B8C7B5'));c.setFont(REG,9)
    c.drawCentredString(PAGE_W/2,112,'Intyget beskriver genomförd utbildning och ger inte i sig behörighet eller garanti till klubbuppdrag.')
    c.setFillColor(WHITE);c.setFont(BOLD,9);c.drawString(62,72,f'UTFÄRDAT  {_safe(issued_at)[:10]}')
    c.drawRightString(PAGE_W-62,72,f'INTYGSKOD  {_safe(code)}')
    c.setFillColor(HexColor('#8FA18E'));c.setFont(REG,7.5);c.drawCentredString(PAGE_W/2,49,'Verifiera intyget: '+_safe(verification_url)[:120])
    c.save();buf.seek(0);return buf.getvalue()

if __name__=='__main__':
    target=Path(__file__).parent/'static'
    (target/'spelarrapport-mall.pdf').write_bytes(render_pdf('player'))
    (target/'motstandarrapport-mall.pdf').write_bytes(render_pdf('opposition'))
    print('Created PDFs')
