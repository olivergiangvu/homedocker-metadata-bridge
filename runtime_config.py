"""Web-managed application settings. No host mounts, Docker access or secret reads over HTTP."""
import fcntl
import json
import os
import re
import secrets
from pathlib import Path
import threading
import urllib.error
import urllib.request
import source_config as sc

# Bounds preserve the already qualified engine's operating envelope.
BOOL = {"PROVIDER_RATINGS_ENABLED":False,"EPISODE_RATINGS_ENABLED":False,
        "IMDB_REFRESH_ENABLED":True,"CATALOG_PASSTHROUGH_ENABLED":False,
        "CHINESE_CATALOG_ENGLISH_META_ENABLED":False,"CHINESE_CATALOG_TITLE_YEAR_ENABLED":False,
        "FINAL_CACHE_ENABLED":True}
INT = {"EPISODE_RATINGS_MIN_VOTES":(20,20,100000),
       "CATALOG_ENRICH_LIMIT":(12,0,24),"CATALOG_ENRICH_WORKERS":(4,1,6),
       "CACHE_ITEMS":(128,32,512),"META_TTL_SECONDS":(1800,30,86400),
       "SEARCH_TTL_SECONDS":(300,15,3600),"UPSTREAM_TIMEOUT":(7,1,15)}
SECRET = ("TRAKT_CLIENT_ID","TMDB_API_KEY")
KEYS = set(BOOL)|set(INT)|set(SECRET)
REV = re.compile(r"[0-9a-f]{32}")
TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]{1,512}")
LOCK = threading.RLock()
Error = sc.ConfigError

def validate(values):
    if not isinstance(values,dict) or set(values)!=KEYS:
        raise Error("Invalid runtime configuration fields")
    for k in BOOL:
        if type(values[k]) is not bool: raise Error("Invalid flag: "+k)
    for k,(_,lo,hi) in INT.items():
        if type(values[k]) is not int or not lo<=values[k]<=hi:
            raise Error("Out of range: "+k)
    for k in SECRET:
        v=values[k]
        if not isinstance(v,str) or (v and not TOKEN.fullmatch(v)):
            raise Error("Invalid credential format: "+k)
    if values["PROVIDER_RATINGS_ENABLED"] and (not values["EPISODE_RATINGS_ENABLED"] or not values["TRAKT_CLIENT_ID"]):
        raise Error("Provider ratings require local IMDb ratings and a Trakt Client ID")
    if values["CHINESE_CATALOG_TITLE_YEAR_ENABLED"] and not values["CHINESE_CATALOG_ENGLISH_META_ENABLED"]:
        raise Error("Year hint requires Chinese/HK English metadata")
    return dict(values)

def bootstrap(env):
    try:
        vals={k:str(env.get(k,"1" if default else "0")).lower() in ("1","true","yes") for k,default in BOOL.items()}
        vals.update({k:int(env.get(k,default)) for k,(default,_,_) in INT.items()})
        vals.update({k:str(env.get(k,"")).strip() for k in SECRET})
        if vals["TMDB_API_KEY"].lower().startswith("bearer "):
            vals["TMDB_API_KEY"]=vals["TMDB_API_KEY"][7:].strip()
        return validate(vals)
    except (TypeError,ValueError):
        raise Error("Invalid bootstrap runtime environment") from None

def record(values):
    return {"revision":secrets.token_hex(16),"values":validate(values)}

def validate_record(r):
    if not isinstance(r,dict) or set(r)!={"revision","values"} or not isinstance(r["revision"],str) or not REV.fullmatch(r["revision"]):
        raise Error("Invalid settings revision")
    return {"revision":r["revision"],"values":validate(r["values"])}

def render_env(values):
    # Single quoted Compose dotenv literals; validated credential alphabet excludes quotes.
    return ("# Generated from Web UI. Do not edit; private mode 0600.\n"+
            "".join(k+"='"+("1" if v is True else "0" if v is False else str(v))+"'\n" for k,v in sorted(validate(values).items()))).encode()

def probe(provider,key):
    if not key: raise Error("Credential is not configured")
    headers={"Accept":"application/json","User-Agent":"HomeDocker-Metadata/1.1"}
    if provider=="trakt":
        url="https://api.trakt.tv/shows/tt22248376"
        headers.update({"trakt-api-key":key,"trakt-api-version":"2"})
    elif provider=="tmdb":
        url="https://api.themoviedb.org/3/configuration"
        if re.fullmatch(r"[a-fA-F0-9]{32}",key): url+="?api_key="+key
        else: headers["Authorization"]="Bearer "+key
    else: raise Error("Unknown rating provider")
    try:
        with sc.open_managed(urllib.request.Request(url,headers=headers),5) as res:
            raw=res.read(262145)
            if res.status!=200 or len(raw)>262144: raise ValueError()
            obj=json.loads(raw)
        if provider=="trakt":
            if obj.get("ids",{}).get("imdb")!="tt22248376": raise ValueError()
        elif not isinstance(obj.get("images"),dict): raise ValueError()
    except urllib.error.HTTPError as exc:
        raise Error("Provider validation failed: HTTP "+str(exc.code)) from None
    except (OSError,ValueError,TypeError,AttributeError):
        raise Error("Provider validation failed or timed out") from None

class Store:
    def __init__(self,directory,env):
        self.dir=Path(directory)
        self.path=self.dir/"runtime-config.json"
        self.env_path=self.dir/"runtime.env"
        self.applying=False
        self.candidate=None
        try:
            s=json.loads(sc.read_private(self.path))
            if not isinstance(s,dict) or set(s)!={"schema","active","draft","approved","activation_error"} or s["schema"]!=1 or type(s["activation_error"]) is not bool:
                raise Error("Invalid persistent runtime configuration")
            s["active"]=validate_record(s["active"])
            if s["draft"] is not None: s["draft"]=validate_record(s["draft"])
            if s["approved"] is not None and (not s["draft"] or s["approved"]!=s["draft"]["revision"]):
                raise Error("Invalid runtime activation marker")
            self.state=s
        except FileNotFoundError:
            self.state={"schema":1,"active":record(bootstrap(env)),"draft":None,"approved":None,"activation_error":False}
            self.save(self.state)
        # Consume approval before trying a candidate. Crash/restart then uses last active.
        if self.state["approved"] is not None:
            self.candidate=self.state["draft"]
            self.save({**self.state,"approved":None,"activation_error":True})
        self.sync()
    def save(self,state):
        sc.atomic(self.path,json.dumps(state,sort_keys=True,separators=(",",":")).encode())
        self.state=state
    def sync(self):
        desired=render_env(self.state["active"]["values"])
        try: same=sc.read_private(self.env_path)==desired
        except FileNotFoundError: same=False
        if not same: sc.atomic(self.env_path,desired)
    def startup_values(self):
        return dict((self.candidate or self.state["active"])["values"])
    def commit_startup(self):
        # Commit only after the primary manifest has passed startup checks.
        if self.candidate is None: return
        with LOCK:
            next_state={**self.state,"active":self.candidate,"draft":None,"approved":None,"activation_error":False}
            # Mirror first; on interrupted commit, next startup regenerates it from active JSON.
            sc.atomic(self.env_path,render_env(self.candidate["values"]))
            self.save(next_state)
            self.candidate=None
    def view(self):
        with LOCK:
            active=self.state["active"]
            draft=self.state["draft"] or active
            def safe(r):
                return {**{k:v for k,v in r["values"].items() if k not in SECRET},
                        **{k+"_CONFIGURED":bool(r["values"][k]) for k in SECRET}}
            try: synced=sc.read_private(self.env_path)==render_env(active["values"])
            except (OSError,ValueError): synced=False
            return {"active":safe(active),"draft":safe(draft),"active_revision":active["revision"],
                    "revision":draft["revision"],"pending_restart":self.state["draft"] is not None,
                    "activation_error":self.state["activation_error"],"applying":self.applying,
                    "env_synced":synced,"bounds":{k:[lo,hi] for k,(_,lo,hi) in INT.items()}}
    def checked(self,action):
        if self.applying: raise Error("Activation already in progress")
        if not isinstance(action,dict): raise Error("Invalid operation")
        current=self.state["draft"] or self.state["active"]
        if action.get("revision")!=current["revision"]: raise Error("Configuration changed; reload")
        return current
    def change(self,action):
        with LOCK:
            current=self.checked(action)
            op=action.get("action")
            if op=="discard":
                self.save({**self.state,"draft":None,"approved":None,"activation_error":False})
            elif op=="test":
                provider=action.get("provider")
                if provider not in ("trakt","tmdb"): raise Error("Unknown rating provider")
                key=current["values"][SECRET[0 if provider=="trakt" else 1]]
                probe(provider,key)
                return {**self.view(),"tested_provider":provider}
            elif op=="save":
                changes=action.get("values")
                if not isinstance(changes,dict) or set(changes)-KEYS: raise Error("Unknown settings")
                values=validate({**current["values"],**changes})
                prior=self.state["active"]["values"]
                for provider,k in zip(("trakt","tmdb"),SECRET):
                    if values[k] and values[k]!=prior[k]: probe(provider,values[k])
                draft=None if values==prior else record(values)
                self.save({**self.state,"draft":draft,"approved":None,"activation_error":False})
            else: raise Error("Unknown operation")
            return self.view()
    def prepare_apply(self,revision):
        with LOCK:
            current=self.checked({"revision":revision})
            if self.state["draft"] is None: raise Error("No pending settings")
            lock=(self.dir/".scheduler.lock").open("a")
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                lock.close()
                raise Error("Refresh or another activation is running") from None
            try:
                self.save({**self.state,"approved":current["revision"],"activation_error":False})
            except BaseException:
                lock.close()
                raise
            self.applying=True
            return lock

def apply_environment(values,env):
    for k,v in values.items():
        env[k]="1" if v is True else "0" if v is False else str(v)
