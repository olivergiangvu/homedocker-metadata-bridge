"""Alpha 3B: isolated, bounded transport prototype. Not imported by runtime.

Only explicit policy clearance permits a real transport. No OAuth, persistence,
automatic retries, arbitrary URLs, or provider data forwarding. Single-threaded
diagnostic use only; a future worker must own scheduling and deduplication.
"""
import datetime as dt
import email.utils
import json
import http.client
import re
import time
import urllib.error
import urllib.request

HOST = "https://api.trakt.tv"
MAX_REQUESTS = 5
MAX_RESPONSE = 2 * 1024 * 1024
MAX_TOTAL = 4 * 1024 * 1024
TIMEOUT = 5.0
BATCH_SECONDS = 20.0

class TransportError(Exception):
    pass

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

class Transport:
    def __init__(self, client_id, *, policy_cleared=False, opener=None,
                 clock=time.monotonic, wall=time.time):
        if policy_cleared is not True:
            raise TransportError("policy_gate_closed")
        if not isinstance(client_id,str) or not re.fullmatch(r"[a-fA-F0-9]{64}",client_id):
            raise TransportError("invalid_client_id")
        self._client_id=client_id
        self._open=opener if opener is not None else urllib.request.build_opener(NoRedirect()).open
        self._clock=clock
        self._wall=wall
        self._requests=0
        self._bytes=0
        self._deadline=clock()+BATCH_SECONDS
        self._blocked_until=0.0
        self._disabled=False
        self._parent=None

    def _retry_after(self,value):
        try:
            if isinstance(value,str) and re.fullmatch(r"[0-9]{1,12}",value):
                return max(1,int(value))
            stamp=email.utils.parsedate_to_datetime(value)
            if stamp.tzinfo is None:
                stamp=stamp.replace(tzinfo=dt.timezone.utc)
            return max(1,stamp.timestamp()-self._wall())
        except (ValueError,TypeError,OverflowError):
            return 60

    def _remaining(self):
        n=self._deadline-self._clock()
        if n<=0:
            raise TransportError("batch_deadline")
        return n

    def _get(self,path):
        if self._disabled:
            raise TransportError("transport_disabled")
        if self._clock()<self._blocked_until:
            raise TransportError("backoff_active")
        if self._requests>=MAX_REQUESTS or self._bytes>=MAX_TOTAL:
            raise TransportError("batch_budget")
        timeout=min(TIMEOUT,self._remaining())
        req=urllib.request.Request(HOST+path,headers={
            "trakt-api-version":"2","trakt-api-key":self._client_id,
            "Accept":"application/json","Accept-Encoding":"identity"},method="GET")
        self._requests+=1
        try:
            with self._open(req,timeout=timeout) as response:
                if response.status!=200 or response.geturl()!=req.full_url:
                    self._disabled=True
                    raise TransportError("unexpected_response")
                if response.headers.get("Content-Encoding","identity").lower()!="identity":
                    raise TransportError("unexpected_encoding")
                cap=min(MAX_RESPONSE,MAX_TOTAL-self._bytes)
                chunks=[]
                size=0
                while True:
                    self._remaining()
                    chunk=response.read(min(65536,cap-size+1))
                    self._bytes+=len(chunk)
                    size+=len(chunk)
                    if size>cap:
                        raise TransportError("response_budget")
                    if not chunk:
                        break
                    chunks.append(chunk)
                self._remaining()
                return json.loads(b"".join(chunks))
        except urllib.error.HTTPError as exc:
            code=exc.code
            retry=exc.headers.get("Retry-After") if exc.headers else None
            exc.close()
            if code in (401,403) or 300<=code<400:
                self._disabled=True
            elif code==429:
                self._blocked_until=self._clock()+self._retry_after(retry)
            elif code>=500:
                self._blocked_until=self._clock()+60
            raise TransportError("http_"+str(code)) from None
        except (OSError,TimeoutError,ValueError,RecursionError,http.client.HTTPException):
            self._blocked_until=self._clock()+60
            raise TransportError("network_or_payload_error") from None

    def show(self,sid):
        if not isinstance(sid,str) or not re.fullmatch(r"tt[0-9]{1,16}",sid):
            raise TransportError("invalid_parent")
        if self._parent is not None:
            raise TransportError("parent_already_bound")
        data=self._get("/shows/"+sid)
        ids=data.get("ids") if isinstance(data,dict) else None
        if (not isinstance(ids,dict) or ids.get("imdb")!=sid
            or type(ids.get("trakt")) is not int or not 0<ids["trakt"]<10**12):
            self._disabled=True
            raise TransportError("parent_mismatch")
        self._parent=ids["trakt"]
        return data

    def season(self,number):
        if self._parent is None:
            raise TransportError("parent_not_bound")
        if type(number) is not int or not 0<=number<=9999:
            raise TransportError("invalid_season")
        data=self._get(f"/shows/{self._parent}/seasons/{number}?extended=full")
        if not isinstance(data,list) or len(data)>20000:
            raise TransportError("invalid_season_payload")
        if any(not isinstance(e,dict) or type(e.get("season")) is not int
               or e["season"]!=number for e in data):
            raise TransportError("season_mismatch")
        return data
