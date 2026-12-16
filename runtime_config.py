"""Private runtime.env: authoritative allowlisted application settings.
The host .env is bootstrap only; infrastructure settings remain host-managed.
"""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import urllib.request
import urllib.parse
import source_config as sc

FLAGS = {
    "CATALOG_PASSTHROUGH_ENABLED":"0",
    "CHINESE_CATALOG_ENGLISH_META_ENABLED":"0",
    "CHINESE_CATALOG_TITLE_YEAR_ENABLED":"0",
    "EPISODE_RATINGS_ENABLED":"0",
    "IMDB_REFRESH_ENABLED":"1",
    "FINAL_CACHE_ENABLED":"1",
    "PROVIDER_RATINGS_ENABLED":"0",
}
NUMBERS = {
    "UPSTREAM_TIMEOUT":("7",1,15),
    "CACHE_ITEMS":("128",32,512),
    "META_TTL_SECONDS":("1800",30,7200),
    "SEARCH_TTL_SECONDS":("300",15,1800),
    "CATALOG_ENRICH_LIMIT":("12",0,24),
    "CATALOG_ENRICH_WORKERS":("4",1,6),
}
SECRETS = ("TRAKT_CLIENT_ID","TMDB_API_KEY")
KEYS = tuple(FLAGS)+tuple(NUMBERS)+SECRETS
# Keep env output compatible with ordinary single-quoted dotenv values.
TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]{1,2048}\Z")
MAX_BYTES = 16384

def validate(values):
    if not isinstance(values,dict) or set(values)!=set(KEYS):
        raise sc.ConfigError("Invalid runtime settings keys")
    out={}
    for k in FLAGS:
        v=values[k]
        if type(v) is bool: v="1" if v else "0"
        if v not in ("0","1"): raise sc.ConfigError("Invalid flag: "+k)
        out[k]=v
    for k,(_,lo,hi) in NUMBERS.items():
        v=values[k]
        if type(v) is int: v=str(v)
        if not isinstance(v,str) or not re.fullmatch(r"[0-9]{1,5}",v) or not lo<=int(v)<=hi:
            raise sc.ConfigError("Invalid range: "+k)
        out[k]=str(int(v))
    for k in SECRETS:
        v=values[k]
        if not isinstance(v,str): raise sc.ConfigError("Invalid credential: "+k)
        v=v.strip()
        if k=="TMDB_API_KEY" and v.lower().startswith("bearer "): v=v[7:].strip()
        if v and not TOKEN.fullmatch(v): raise sc.ConfigError("Invalid credential format: "+k)
        out[k]=v
    if out["PROVIDER_RATINGS_ENABLED"]=="1" and (out["EPISODE_RATINGS_ENABLED"]!="1" or not out["TRAKT_CLIENT_ID"]):
        raise sc.ConfigError("Provider ratings require local IMDb ratings and a Trakt Client ID")
    if out["CHINESE_CATALOG_TITLE_YEAR_ENABLED"]=="1" and out["CHINESE_CATALOG_ENGLISH_META_ENABLED"]!="1":
        raise sc.ConfigError("Year hint requires Chinese/HK English metadata")
    return out

def bootstrap(env):
    v={}
    for k,d in FLAGS.items():
        raw=str(env.get(k,d)).lower()
        if raw not in ("0","1","true","false","yes","no"): raise sc.ConfigError("Invalid bootstrap flag: "+k)
        v[k]="1" if raw in ("1","true","yes") else "0"
    for k,(d,lo,hi) in NUMBERS.items(): v[k]=str(env.get(k,d))
    for k in SECRETS: v[k]=str(env.get(k,""))
    return validate(v)

def encode(values):
    v=validate(values)
    return ("# Managed by Metadata Aggregator Web UI; do not edit concurrently.\n"+
        "".join(k+"='"+v[k]+"'\n" for k in KEYS)).encode("ascii")

def decode(raw):
    if len(raw)>MAX_BYTES: raise sc.ConfigError("Runtime environment too large")
    try: lines=raw.decode("ascii").splitlines()
    except UnicodeError: raise sc.ConfigError("Invalid runtime environment") from None
    v={}
    for line in lines:
        if not line or line.startswith("#"): continue
        m=re.fullmatch(r"([A-Z_]+)='([^']*)'",line)
        if not m or m[1] in v: raise sc.ConfigError("Invalid runtime environment")
        v[m[1]]=m[2]
    return validate(v)

def revision(v):
    return hashlib.sha256(encode(v)).hexdigest()

def probe(provider,key):
    # Fixed destinations, no redirects or ambient proxy; never log request URLs/keys.
    if provider=="TRAKT_CLIENT_ID":
        url="https://api.trakt.tv/shows/tt22248376"
        headers={"trakt-api-key":key,"trakt-api-version":"2"}
    else:
        url="https://api.themoviedb.org/3/configuration"
        headers={}
        if re.fullmatch(r"[a-fA-F0-9]{32}",key):
            url+="?"+urllib.parse.urlencode({"api_key":key})
        else: headers["Authorization"]="Bearer "+key
    headers.update({"Accept":"application/json","User-Agent":"MetadataAggregator/1.1"})
    try:
        with sc.open_managed(urllib.request.Request(url,headers=headers),5) as res:
            raw=res.read(65537)
            if res.status!=200 or len(raw)>65536: raise ValueError()
            obj=json.loads(raw)
        if provider=="TRAKT_CLIENT_ID":
            if obj.get("ids",{}).get("imdb")!="tt22248376": raise ValueError()
        elif not isinstance(obj.get("images"),dict): raise ValueError()
    except Exception:
        raise sc.ConfigError("Credential validation failed: "+provider) from None

class Store:
    def __init__(self,directory,env):
        self.dir=Path(directory)
        self.path=self.dir/"runtime.env"
        self.applying=False
        with sc.LOCK:
            try: self.active=decode(sc.read_private(self.path))
            except FileNotFoundError:
                self.active=bootstrap(env)
                sc.atomic(self.path,encode(self.active))

    def view(self):
        with sc.LOCK:
            return {"revision":revision(self.active),"applying":self.applying,
                "settings":{k:self.active[k] for k in (*FLAGS,*NUMBERS)},
                "credentials":{k:bool(self.active[k]) for k in SECRETS},
                "persistent":True,"managed_file":"ratings-data/runtime.env"}

    def prepare_apply(self,action):
        # Hold the scheduler lock through process restart. A failed validation
        # never writes the file; atomic replacement is the only commit point.
        with sc.LOCK:
            if self.applying: raise sc.ConfigError("Activation already in progress")
            if not isinstance(action,dict) or action.get("action")!="apply" or action.get("revision")!=revision(self.active):
                raise sc.ConfigError("Configuration changed; reload before applying")
            patch=action.get("settings",{})
            if not isinstance(patch,dict) or not set(patch)<=set(KEYS):
                raise sc.ConfigError("Unknown managed setting")
            candidate=validate({**self.active,**patch})
            if candidate==self.active: raise sc.ConfigError("No pending changes")
            lock=(self.dir/".scheduler.lock").open("a")
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                lock.close()
                raise sc.ConfigError("IMDb refresh or another activation is running") from None
            try:
                if decode(sc.read_private(self.path))!=self.active:
                    raise sc.ConfigError("Persistent environment changed outside Web UI; restart or inspect")
                if (self.dir/"sources.apply.json").exists():
                    raise sc.ConfigError("Source activation pending")
                for k in SECRETS:
                    if candidate[k] and (candidate[k]!=self.active[k] or
                        candidate["PROVIDER_RATINGS_ENABLED"]=="1" and self.active["PROVIDER_RATINGS_ENABLED"]!="1"):
                        probe(k,candidate[k])
                sc.atomic(self.path,encode(candidate))
                self.applying=True
                return lock,revision(candidate)
            except BaseException:
                lock.close()
                raise
