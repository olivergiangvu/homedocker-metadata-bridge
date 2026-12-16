"""Private source configuration, staged activation, and explicitly approved origins."""
import hashlib
import fcntl
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import threading
import urllib.parse
import urllib.request

MAX_SECONDARY = 8
MAX_CONFIG = 65536
MAX_BODY = 4 * 1024 * 1024
ID = re.compile(r"(?:tvdb|s[0-9a-f]{12})\Z")
LOCK = threading.RLock()


class ConfigError(ValueError):
    pass


def split_url(value, manifest=True):
    if not isinstance(value, str) or len(value)>4096 or any(ord(c)<33 or ord(c)>126 for c in value):
        raise ConfigError("Invalid URL")
    try:
        u=urllib.parse.urlsplit(value)
        port=u.port
    except ValueError:
        raise ConfigError("Invalid URL") from None
    if u.scheme not in ("http","https") or not u.hostname or u.username or u.password or u.query or u.fragment or "\\" in value:
        raise ConfigError("Use HTTP(S) URL without authority credentials, query or fragment")
    if manifest and (u.port or (443 if u.scheme=="https" else 80)) in (18123,18124):
        raise ConfigError("Do not use the aggregator listeners as a source")
    if manifest and not u.path.endswith("/manifest.json"):
        raise ConfigError("URL must end in /manifest.json")
    if not manifest and u.path not in ("","/"):
        raise ConfigError("Addon base URL must be an origin")
    if manifest and (re.search(r"%(?:2f|5c|2e|00)",u.path,re.I) or any(x in (".","..") for x in u.path.split("/"))):
        raise ConfigError("Invalid manifest path")
    return u


def origin(value):
    u=split_url(value,False)
    host=u.hostname.lower()
    if ":" in host: host="["+host+"]"
    return u.scheme+"://"+host+(":"+str(u.port) if u.port and u.port!=(443 if u.scheme=="https" else 80) else "")


def addon_base(value):
    # Accept either the existing full manifest link or its base origin.
    if isinstance(value,str):
        value=value.strip()
        if value.endswith("/manifest.json"):
            value=value[:-len("/manifest.json")]
    base=origin(value)
    if urllib.parse.urlsplit(base).port==18124:
        raise ConfigError("Use the addon endpoint, not the private console")
    return base


def url_origin(value):
    u=split_url(value)
    return origin(u.scheme+"://"+u.netloc)


def read_private(path):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,"rb") as f:
        s=os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_size>MAX_CONFIG or s.st_mode & 0o077:
            raise ConfigError("Private configuration permissions or size invalid")
        return f.read(MAX_CONFIG+1)


def atomic(path,value):
    fd,name=tempfile.mkstemp(prefix=".source-config-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(value);f.flush();os.fsync(f.fileno())
        os.replace(name,path)
        dfd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try: os.fsync(dfd)
        finally: os.close(dfd)
    finally:
        Path(name).unlink(missing_ok=True)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


# Disable ambient proxy settings and all redirects for UI-managed sources.
OPENER=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())


def open_managed(request,timeout):
    return OPENER.open(request,timeout=timeout)


def probe(url):
    try:
        req=urllib.request.Request(url,headers={"Accept":"application/json","User-Agent":"MetadataAggregator/1.0"})
        with open_managed(req,7) as response:
            raw=response.read(MAX_BODY+1)
            if response.status!=200 or len(raw)>MAX_BODY: raise ValueError()
            obj=json.loads(raw)
        if not isinstance(obj,dict) or not isinstance(obj.get("id"),str) or not isinstance(obj.get("resources"),list) or not isinstance(obj.get("catalogs",[]),list):
            raise ValueError()
        if obj["id"]=="com.homedocker.metadata-bridge":
            raise ValueError()
        return obj
    except (OSError,ValueError,TypeError):
        raise ConfigError("Source manifest unavailable or invalid") from None


def resources(obj):
    return {x if isinstance(x,str) else x.get("name") for x in obj["resources"] if isinstance(x,str) or isinstance(x,dict) and isinstance(x.get("name"),str)}


def record(ident,name,url,enabled=True):
    if not isinstance(name,str) or not 1<=len(name.strip())<=80 or any(ord(c)<32 for c in name):
        raise ConfigError("Name must contain 1–80 printable characters")
    split_url(url)
    if type(enabled) is not bool: raise ConfigError("Invalid enabled flag")
    return {"id":ident,"name":name.strip(),"url":url,"enabled":enabled}


def fingerprint(c):
    return hashlib.sha256(json.dumps(c,sort_keys=True,separators=(",",":")).encode()).hexdigest()


class Store:
    def __init__(self,directory,sh,sh2):
        self.dir=Path(directory)
        self.path=self.dir/"sources.json"
        self.pending_path=self.dir/"sources.pending.json"
        self.manifest_path=self.dir/"addon-manifest.json"
        self.apply_path=self.dir/"sources.apply.json"
        self.applying=False
        self.token_path=self.dir/"source-admin.token"
        self.origins_path=self.dir/"source-origins.json"
        self.defaults={"schema":1,"primary":record("sh","SH / AIOMetadata",sh),"secondary":[record("tvdb","SH2 / TVDB",sh2)],"addon_base":""}
        self.active=self.load(self.path)
        self.activation_error=False
        self.refresh_managed()

    def refresh_managed(self):
        self.managed={x["id"] for x in [self.active["primary"],*self.active["secondary"]]
                      if x["id"] not in ("sh","tvdb") or x["url"]!=next((y["url"] for y in [self.defaults["primary"],*self.defaults["secondary"]] if y["id"]==x["id"]),None)}

    def allowed(self):
        allowed={url_origin(x["url"]) for x in [self.defaults["primary"],*self.defaults["secondary"]]}
        try: extra=json.loads(read_private(self.origins_path))
        except FileNotFoundError: extra=[]
        if not isinstance(extra,list) or len(extra)>32: raise ConfigError("Invalid origin allowlist")
        allowed.update(origin(x) for x in extra)
        return allowed

    def validate(self,c):
        if not isinstance(c,dict) or type(c.get("schema")) is not int or c.get("schema")!=1 or not isinstance(c.get("primary"),dict) or not isinstance(c.get("secondary"),list) or len(c["secondary"])>MAX_SECONDARY:
            raise ConfigError("Invalid source configuration")
        p=c["primary"]
        if p.get("id")!="sh" or p.get("enabled") is not True:
            raise ConfigError("Exactly one enabled primary required")
        primary=record("sh",p.get("name"),p.get("url"))
        secondary=[]
        ids={"sh"};urls={primary["url"]}
        for x in c["secondary"]:
            if not isinstance(x,dict) or not isinstance(x.get("id"),str) or not ID.fullmatch(x["id"]) or x["id"] in ids:
                raise ConfigError("Invalid or duplicate source ID")
            r=record(x["id"],x.get("name"),x.get("url"),x.get("enabled"))
            if r["url"] in urls: raise ConfigError("Duplicate source URL")
            ids.add(r["id"]);urls.add(r["url"]);secondary.append(r)
        allowed=self.allowed()
        for r in [primary,*secondary]:
            if url_origin(r["url"]) not in allowed:
                raise ConfigError("Source origin is not approved on this host")
        base=c.get("addon_base","")
        if not isinstance(base,str): raise ConfigError("Invalid addon base")
        if base: base=origin(base)
        return {"schema":1,"primary":primary,"secondary":secondary,"addon_base":base}

    def load(self,path=None):
        if path is None:
            try: return self.validate(json.loads(read_private(self.pending_path)))
            except FileNotFoundError: return self.load(self.path)
            except (OSError,ValueError,TypeError): raise ConfigError("Pending source configuration invalid") from None
        try: return self.validate(json.loads(read_private(path)))
        except FileNotFoundError: return self.defaults
        except (OSError,ValueError,TypeError): raise ConfigError("Private source configuration invalid") from None

    def activate_pending(self):
        # Called only on process startup before caches or HTTP handlers run.
        with LOCK:
            try:
                candidate=self.validate(json.loads(read_private(self.pending_path)))
                approved=json.loads(read_private(self.apply_path))
                if approved!=fingerprint(candidate):
                    raise ConfigError("Pending configuration was not approved for activation")
            except FileNotFoundError: return
            except (OSError,ValueError,TypeError):
                self.activation_error=True
                return
            try:
                if candidate["primary"]["url"]!=self.active["primary"]["url"]:
                    if "meta" not in resources(probe(candidate["primary"]["url"])):
                        raise ConfigError("Invalid primary")
                atomic(self.path,json.dumps(candidate,separators=(",",":"),ensure_ascii=True).encode())
                self.active=candidate
                self.refresh_managed()
                self.pending_path.unlink(missing_ok=True)
            except (OSError,ValueError):
                self.activation_error=True
            finally:
                self.apply_path.unlink(missing_ok=True)

    def seed_manifest(self,value):
        # Provisioning is explicit; never derive a public address from UI Host.
        with LOCK:
            try: return addon_base(json.loads(read_private(self.manifest_path)))
            except FileNotFoundError:
                base=self.active["addon_base"] or addon_base(value)
                atomic(self.manifest_path,json.dumps(base).encode())
                return base

    def prepare_apply(self,revision):
        # Hold the scheduler flock until the process exits. No Docker socket.
        with LOCK:
            if self.applying: raise ConfigError("Activation already in progress")
            c=self.load()
            if revision!=fingerprint(c): raise ConfigError("Configuration changed; reload and try again")
            if not any(c[k]!=self.active[k] for k in ("primary","secondary")):
                raise ConfigError("No pending source changes")
            lock=(self.dir/".scheduler.lock").open("a")
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                lock.close()
                raise ConfigError("IMDb refresh is running; apply when it completes") from None
            try:
                atomic(self.apply_path,json.dumps(fingerprint(c)).encode())
            except BaseException:
                lock.close()
                raise
            self.applying=True
            return lock

    def bases(self):
        return {x["id"]:x["url"].rsplit("/manifest.json",1)[0] for x in [self.active["primary"],*self.active["secondary"]] if x["enabled"]}

    def initialize_admin(self):
        with LOCK:
            try: read_private(self.token_path)
            except FileNotFoundError: atomic(self.token_path,(secrets.token_urlsafe(32)+"\n").encode())

    def authorized(self,header):
        try: token=read_private(self.token_path).decode().strip()
        except (OSError,ValueError): return False
        return len(token)>=32 and hmac.compare_digest(header or "", "Bearer "+token)

    def view(self):
        with LOCK:
            c=self.load()
            def safe(x):
                return {"id":x["id"],"name":x["name"],"origin":url_origin(x["url"]),"enabled":x["enabled"],
                        "role":"primary" if x["id"]=="sh" else "secondary",
                        "capability":"canonical" if x["id"]=="sh" else "verified legacy enrichment" if x["id"]=="tvdb" else "catalog/search"}
            try: base=addon_base(json.loads(read_private(self.manifest_path)))
            except FileNotFoundError: base=self.active["addon_base"]
            configured=bool(base)
            if not base: base="http://127.0.0.1:18123"
            return {"primary":safe(c["primary"]),"secondary":[safe(x) for x in c["secondary"]],
                    "active_primary":safe(self.active["primary"]),
                    "active_secondary":[safe(x) for x in self.active["secondary"]],
                    "addon_manifest":base+"/manifest.json", "manifest_configured":configured, "active_revision":fingerprint(self.active), "applying":self.applying,
                    "revision":fingerprint(c),"pending_restart":any(c[k]!=self.active[k] for k in ("primary","secondary")),"activation_error":self.activation_error,"max_secondary":MAX_SECONDARY}

    def change(self,action):
        # Optimistic revision + mutex prevents concurrent lost edits. No in-flight config mutation.
        with LOCK:
            if self.applying: raise ConfigError("Activation already in progress")
            if not isinstance(action,dict): raise ConfigError("Invalid operation")
            c=self.load()
            if action.get("revision")!=fingerprint(c): raise ConfigError("Configuration changed; reload and try again")
            op=action.get("action")
            ident=action.get("id")
            if op=="discard":
                self.pending_path.unlink(missing_ok=True)
                self.apply_path.unlink(missing_ok=True)
                self.activation_error=False
                return self.view()
            if op=="manifest":
                base=addon_base(action.get("url"))
                atomic(self.manifest_path,json.dumps(base).encode())
                return self.view()
            elif op=="add":
                if len(c["secondary"])>=MAX_SECONDARY: raise ConfigError("Secondary limit reached")
                c={**c,"secondary":[*c["secondary"],record("s"+secrets.token_hex(6),action.get("name"),action.get("url"))]}
            elif op in ("edit","delete","toggle"):
                old=next((x for x in [c["primary"],*c["secondary"]] if x["id"]==ident),None)
                if old is None: raise ConfigError("Unknown source")
                if ident=="sh" and (op!="edit" or action.get("confirm_primary") is not True):
                    raise ConfigError("Primary replacement requires explicit confirmation")
                if op=="delete":
                    c={**c,"secondary":[x for x in c["secondary"] if x["id"]!=ident]}
                else:
                    r=record(ident,action.get("name",old["name"]),action.get("url") or old["url"],action.get("enabled",old["enabled"]))
                    if ident=="sh": c={**c,"primary":r}
                    else: c={**c,"secondary":[r if x["id"]==ident else x for x in c["secondary"]]}
            else: raise ConfigError("Unknown operation")
            c=self.validate(c)
            previous=self.load()
            oldmap={x["id"]:x for x in [previous["primary"],*previous["secondary"]]}
            for r in [c["primary"],*c["secondary"]]:
                old=oldmap.get(r["id"])
                if r["enabled"] and (old is None or not old["enabled"] or old["url"]!=r["url"]):
                    obj=probe(r["url"])
                    required="meta" if r["id"] in ("sh","tvdb") else "catalog"
                    if required not in resources(obj): raise ConfigError("Source lacks required "+required+" capability")
            encoded=json.dumps(c,separators=(",",":"),ensure_ascii=True).encode()
            if len(encoded)>MAX_CONFIG: raise ConfigError("Source configuration too large")
            atomic(self.pending_path,encoded)
            return self.view()
