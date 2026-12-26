"""写舞台用的小工具：把常用片段拼成 JSON 舞台包。

用法：from stage_kit import *；最后 pack("id", "mystery", "标题", "前提", ...)。
输出目录默认是训练舞台目录，写盲测舞台时先 set_out("…/narrative/blind/")。
产出的 JSON 才是正式内容，这里只是省手写。
"""
import json
from pathlib import Path

OUT = str(Path(__file__).resolve().parent.parent / "src/loki/packs/narrative") + "/"


def set_out(d):
    global OUT
    OUT = d.rstrip("/") + "/"

M=["move","accept_invite","examine","ask","tell","accuse","thaw"]
R=["move","accept_invite","help","repay","ask_favor","gather","use_own","reciprocity"]
P=["promise","keep","apologize","promise_lapse","promise_arc","betrayal_repair"]
C=["move","accept_invite","tell","call_vote","vote","resolve","enact","persuade"]
G=["pledge","decline"]
def A(name,cares=None,warmth=.5,**bias): 
    d={"name":name,"cares":cares or {},"warmth":warmth}
    if bias: d["bias"]=bias
    return d
def goal(o,done,fail=(),stakes=.6,text=""): return dict(owner=o,done=list(done),fail=list(fail),stakes=stakes,text=text)
SOLVE=lambda t="查明真相",s=.8: goal("player",["concluded()=truth"],["concluded()!=?","concluded()!=truth"],s,t)
def clue(text,attr,place="",held=(),guarded=0,hidden=False,lies=None):
    d=dict(text=text,attr=attr)
    if place:d["place"]=place
    if held:d["held"]=list(held)
    if guarded:d["guarded"]=guarded
    if hidden:d["hidden"]=True
    if lies:d["lies"]=lies
    return d
def opp(id,beat,do,text,when=()):
    d=dict(id=id,beat=beat,do=list(do),text=text)
    if when:d["if"]=list(when)
    return d
def rule(id,do,text,at=None,when=(),imp=.6,once=True,kind=None,**k):
    d=dict(id=id,do=list(do),text=text,importance=imp,kind=kind or id)
    if at is not None:d["at"]=at
    if when:d["if"]=list(when)
    if not once:d["once"]=False
    d.update(k); return d
def act(id,params,when,cases=None,do=None,text="",imp=.5,cost=.15,by="any",tags=(),serves=None):
    d={"id":id,"by":by,"params":params,"if":list(when),"cost":cost,"importance":imp}
    if tags:d["tags"]=list(tags)
    if serves:d["serves"]=serves
    if cases:d["cases"]=cases
    else:d["do"]=list(do);d["text"]=text
    return d
def case(do,kind,text,when=(),p=None,imp=None):
    d=dict(do=list(do),kind=kind,text=text)
    if when:d["if"]=list(when)
    if p:d["p"]=p
    if imp:d["importance"]=imp
    return d
def pack(id,mech,title,premise,**k):
    d=dict(id=id,family=id,mechanism=mech,title=title,premise=premise,**k)
    # 紧凑但可读：顶层每键一行
    s="{\n"+",\n".join(" "+json.dumps(a,ensure_ascii=False)+": "+json.dumps(b,ensure_ascii=False) for a,b in d.items())+"\n}\n"
    open(OUT+id+".json","w").write(s)
END=[["concluded()!=?"]]
