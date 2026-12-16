"use strict";
const $=id=>document.getElementById(id);
const pages={overview:["Overview","Live application observability"],providers:["Providers & Catalogs","Observed upstream requests and enrichment"],cache:["Cache & Performance","Bounded memory caches and request latency"],ratings:["IMDb & Refresh","Local index and maintenance lifecycle"],system:["System & Diagnostics","Container resource accounting and safe events"],sources:["Sources & Manifest","Manage one primary and supplementary sources"],settings:["Configuration","Manage runtime settings and provider credentials"]};
let page="overview",data=null,timer=null,active=false,last=null,cpu=null,failures=0;
const history={cpu:[],ram:[]};
const nf=new Intl.NumberFormat("en-US");
const numeric=v=>typeof v==="number"&&Number.isFinite(v);
const num=v=>numeric(v)?nf.format(v):"—";
const ms=v=>numeric(v)?v.toFixed(2)+" ms":"—";
const mib=v=>numeric(v)?(v/1048576).toFixed(2)+" MiB":"—";
const gib=v=>numeric(v)?(v/1073741824).toFixed(2)+" GiB":"—";
const yes=v=>v===true?"Enabled":v===false?"Disabled":"—";
const date=v=>v?new Date(typeof v==="number"?v*1000:v).toLocaleString("en-GB",{timeZone:"Asia/Bangkok",dateStyle:"medium",timeStyle:"medium"})+" (UTC+7)":"—";
function duration(v){if(!numeric(v))return "—";let n=Math.max(0,Math.floor(v));return [n>=86400?Math.floor(n/86400)+"d":null,n>=3600?Math.floor(n%86400/3600)+"h":null,Math.floor(n%3600/60)+"m",n%60+"s"].filter(Boolean).join(" ");}
function el(tag,cls,text){const node=document.createElement(tag);if(cls)node.className=cls;if(text!==undefined&&text!==null)node.textContent=String(text);return node;}
function add(parent,...children){parent.append(...children);return parent;}
function grid(parent,cls=""){const n=el("div","grid "+cls);parent.append(n);return n;}
function heading(parent,t){parent.append(el("h2","section-title",t));}
function card(parent,title,cls=""){const n=el("article","card "+cls);if(title)n.append(el("h2","",title));parent.append(n);return n;}
function note(parent,t){parent.append(el("p","note",t));}
function row(parent,label,value,cls=""){return add(parent,add(el("div","row"),el("span","row-label",label),el("span","row-value "+cls,value??"—")));}
function kpi(parent,label,value,detail,cls=""){const n=card(parent,null);add(n,el("div","kpi-label",label),el("div","kpi-value "+cls,value),el("div","kpi-note",detail));return n;}
function table(parent,headers,rows){const wrap=el("div","table-wrap"),t=el("table"),head=el("thead"),tr=el("tr");headers.forEach(x=>tr.append(el("th","",x)));head.append(tr);t.append(head);const body=el("tbody");for(const line of rows){const r=el("tr");line.forEach(x=>r.append(el("td","",x??"—")));body.append(r);}t.append(body);wrap.append(t);parent.append(wrap);}
function progress(parent,label,value,max){add(parent,add(el("div","bar-label"),el("span","",label),el("span","",mib(value)+" / "+mib(max))));if(numeric(value)&&numeric(max)&&max>0){const p=el("progress");p.max=max;p.value=Math.min(value,max);p.setAttribute("aria-label",label);parent.append(p);}}
function percentile(r,bounds,p){if(!r||!r.count)return "—";let n=0;for(let i=0;i<r.buckets.length;i++){n+=r.buckets[i];if(n>=Math.ceil(r.count*p))return i<bounds.length?"≤ "+bounds[i]+" ms":"> "+bounds.at(-1)+" ms";}return "—";}
function chart(parent,values,label){if(values.length<2){note(parent,"Collecting browser-session samples…");return;}const ns="http://www.w3.org/2000/svg",svg=document.createElementNS(ns,"svg");svg.setAttribute("viewBox","0 0 300 70");svg.setAttribute("preserveAspectRatio","none");svg.setAttribute("class","chart");svg.setAttribute("role","img");svg.setAttribute("aria-label",label);const line=document.createElementNS(ns,"polyline");const max=Math.max(...values,1);line.setAttribute("points",values.map((v,i)=>[i/(values.length-1)*300,65-v/max*58].join(",")).join(" "));line.setAttribute("class","chart-line");svg.append(line);parent.append(svg);note(parent,"Last "+values.length+" samples in this browser; scale max "+max.toFixed(1)+".");}
function status(s){return s===true?["Observed OK","ok"]:s===false?["Last fetch failed","warn"]:["Not observed",""];}
function cacheTotal(d){return ["raw","search","final"].reduce((n,k)=>n+d.cache[k].bytes,0)+(d.identity?.queue_bytes||0)+(d.identity?.cache_bytes||0);}
function renderOverview(root,d){const g=grid(root,"kpis");kpi(g,"Application","v"+d.version,"Uptime "+duration(d.uptime_seconds),"ok");kpi(g,"Indexed episodes",num(d.ratings.rated_rows),d.ratings.status||"Unknown");kpi(g,"Cache payload",mib(cacheTotal(d)),"28 MiB serialized budget");kpi(g,"Container working set",mib(d.system.memory_working_set_estimate),"Estimate; includes active file cache");heading(root,"Components");const p=grid(root);const health=card(p,"Service health");row(health,"HTTP application","Healthy","ok");for(const [k,v] of Object.entries(d.providers)){const [text,cls]=status(v.last_ok);row(health,(v.name||k)+(k==="sh"?" · Primary":" · Secondary"),text,cls);}row(health,"IMDb index",d.ratings.status,d.ratings.status==="ready"?"ok":"warn");row(health,"Maintenance",d.refresh.enabled?d.refresh.phase:"Disabled");row(health,"Final cache",yes(d.configuration.final_cache));note(health,"Upstream status reflects last real fetch, not an active probe.");const traffic=card(p,"Metadata traffic");row(traffic,"Advertised catalogs",num(d.manifest.catalogs));row(traffic,"Search descriptors",num(d.manifest.searches));row(traffic,"Series responses",num(d.requests.series.count));row(traffic,"Series p50 (bucket)",percentile(d.requests.series,d.latency_bucket_upper_ms,.5));row(traffic,"Final cache hits",num(d.cache.final.hits));row(traffic,"Next weekly refresh",date(d.refresh.next_weekly_at));note(traffic,"Catalog count becomes available after a real addon manifest request.");}
function renderProviders(root,d){const g=grid(root);for(const [key,p] of Object.entries(d.providers)){const c=card(g,(p.name||key)+(key==="sh"?" · Primary":" · Secondary"));const [text,cls]=status(p.last_ok);row(c,"Last observed state",text,cls);row(c,"Last observed request",date(p.last_at));row(c,"Last fetch latency",ms(p.last_ms));row(c,"Successful fetches",num(p.ok));row(c,"Failed fetches",num(p.errors));row(c,"Source catalog descriptors",num(p.catalogs));row(c,"Source search descriptors",num(p.searches));row(c,"Role",key==="sh"?"Primary; existing Watch State contract":key==="tvdb"?"Verified fallback":"Catalog/search supplement");}
heading(root,"Catalog and identity enrichment");const e=grid(root),a=card(e,"Catalogs & artwork"),b=card(e,"Metadata localization & identity");row(a,"Advertised catalogs",num(d.manifest.catalogs));row(a,"Search descriptors",num(d.manifest.searches));row(a,"Manifest observed",date(d.manifest.observed_at));row(a,"Movie ClearLogo added",num(d.enrichment.movie_logos));row(a,"Catalog preview logos added",num(d.enrichment.catalog_logos));row(a,"Collection links rebound",num(d.enrichment.collection_rebound));row(a,"Unresolved collection links",num(d.enrichment.collection_unresolved));row(b,"Series fields / episodes enriched",num(d.enrichment.series_changed));row(b,"Identity mismatch safeguards",num(d.enrichment.identity_mismatch));row(b,"Chinese/HK English results",num(d.enrichment.localization_served));row(b,"Localization unavailable / mismatch",num(d.enrichment.localization_rejected));row(b,"English metadata",yes(d.configuration.chinese_english));row(b,"Verified year hint",yes(d.configuration.chinese_year));note(b,"Counters since process start; cached responses do not rerun enrichment.");}
function renderCache(root,d){const c=d.cache,g=grid(root,"kpis");kpi(g,"Total serialized payload",mib(cacheTotal(d)),"28 MiB budget");kpi(g,"Final hits",num(c.final.hits),"Since process start");let total=c.final.hits+c.final.misses;kpi(g,"Final hit ratio",total?(100*c.final.hits/total).toFixed(1)+"%":"—","Measured cache lookups");kpi(g,"Active raw flights",num(c.raw_flights.active),"Joined: "+num(c.raw_flights.joined));heading(root,"Cache layers");const cards=grid(root);for(const key of ["raw","search","final"]){const x=c[key],n=card(cards,key[0].toUpperCase()+key.slice(1)+" cache");progress(n,"Resident payload",x.bytes,x.max_bytes);row(n,"Entries",num(x.entries)+" / "+num(x.max_items));row(n,"Hits / misses",num(x.hits)+" / "+num(x.misses));row(n,"Evictions / expired removals",num(x.evictions)+" / "+num(x.expired));row(n,"Expired but still resident",num(x.expired_resident));row(n,"TTL",key==="raw"?d.configuration.raw_ttl_seconds+"s / catalog "+d.configuration.catalog_ttl_seconds+"s":key==="search"?d.configuration.search_positive_ttl_seconds+"s / empty "+d.configuration.search_empty_ttl_seconds+"s":d.configuration.final_ttl_seconds+"s (upper bound)");}const f=card(cards,"Single-flight");row(f,"Raw active",num(c.raw_flights.active));row(f,"Raw joined",num(c.raw_flights.joined));row(f,"Raw upstream fetches",num(c.raw_flights.fetches));row(f,"Search active / joined",num(c.search_active)+" / "+num(c.search.joined));row(f,"Final active",num(c.final_active));note(f,"Reading this dashboard does not purge cache entries or change recency.");heading(root,"HTTP response metrics");const t=card(root,"Since process start");table(t,["Route","Requests","HTTP ≥400","Mean","P50 bucket","P95 bucket"],Object.entries(d.requests).map(([k,r])=>[k,num(r.count),num(r.errors),ms(r.mean_ms),percentile(r,d.latency_bucket_upper_ms,.5),percentile(r,d.latency_bucket_upper_ms,.95)]));note(t,"Buckets are upper bounds, not exact percentiles. Mixed cold and warm requests; not the offline benchmark.");}
function renderRatings(root,d){const x=d.ratings,r=d.refresh,g=grid(root,"kpis");kpi(g,"Rated episode rows",num(x.rated_rows),"Local IMDb reference");kpi(g,"Source mappings",num(x.mapping_rows),"Valid episode slots scanned");kpi(g,"Index size",mib(x.bytes),x.layout||"—");kpi(g,"Refresh status",r.enabled?r.phase:"Disabled","Attempts "+num(r.attempts)+" / "+num(r.max_attempts),r.phase==="success"?"ok":r.phase==="retry"||r.phase==="exhausted"?"warn":"");const a=grid(root);const c=card(a,"Snapshot");row(c,"Status",x.status);row(c,"Schema",num(x.schema));row(c,"Stored episode rows",num(x.episode_rows));row(c,"Minimum IMDb votes",num(x.min_votes));row(c,"Built at",date(x.built_at));row(c,"Age",duration(x.age_seconds));note(c,"Valid upstream scores are retained. Only identity-verified episode ratings are added.");const q=card(a,"Weekly maintenance");row(q,"Automatic refresh",yes(r.enabled));row(q,"Schedule",r.schedule||"—");row(q,"Next weekly slot",date(r.next_weekly_at));row(q,"Retry due",date(r.retry_at));row(q,"Retry interval",duration(r.retry_seconds));row(q,"Last recorded completion",date(r.completed_at));row(q,"Current elapsed",duration(r.elapsed_seconds));row(q,"Native phase",r.native_stage?({ratings:"Rating import",rated:"Rated episode scan",siblings:"Ambiguity scan",titles:"Title matching"}[r.native_stage]||"Unknown"):r.phase==="running"?"Between phases / preparing":"—");note(q,"Prior refresh duration is not stored in the frozen scheduler state. No simulated progress or percentage.");heading(root,"Rating enrichment");const b=card(root,"Since process start (uncached work)");row(b,"IMDb ratings added",num(d.enrichment.ratings_added));row(b,"Native ratings retained",num(d.enrichment.ratings_native));row(b,"Unqualified / rejected episodes",num(d.enrichment.ratings_rejected));row(b,"Index unavailable events",num(d.enrichment.index_unavailable));heading(root,"Identity resolution · Shadow");const y=d.identity||{},z=card(root,"Local diagnostics");row(z,"Mode",y.enabled?"Shadow only":"Disabled");row(z,"Trakt", "Disabled");row(z,"Pending candidates (resident valid results)",num(y.pending_candidates));row(z,"Jobs queued / active",num(y.queued_now)+" / "+num(y.active));row(z,"Completed / failed",num(y.completed??0)+" / "+num(y.failed??0));row(z,"Joined / cache reuse",num(y.joined??0)+" / "+num(y.cache_hits??0));row(z,"Stale drops / queue full",num(y.stale_dropped??0)+" / "+num(y.queue_full??0));row(z,"New ratings applied",num(y.ratings_applied??0));if(y.enabled){progress(z,"Identity job payload",y.queue_bytes,y.queue_max_bytes);progress(z,"Identity evidence cache",y.cache_bytes,y.cache_max_bytes);}note(z,"Pending evidence is not approved identity. No new ratings or external requests. Startup opt-in only.");}
function renderSystem(root,d){const s=d.system,g=grid(root,"kpis");const a=kpi(g,"Container CPU",numeric(cpu)?cpu.toFixed(2)+"%":"—","Delta; one CPU = 100%");const b=kpi(g,"Working set estimate",mib(s.memory_working_set_estimate),"Memory.current minus inactive file");kpi(g,"Peak cgroup memory",mib(s.memory_peak),"Includes filesystem cache");kpi(g,"Process RSS",mib(s.process_rss),"Python process only");chart(a,history.cpu,"Container CPU history");chart(b,history.ram,"Working set MiB history");heading(root,"Runtime resources");const e=grid(root),m=card(e,"CPU & memory"),i=card(e,"Storage & I/O");row(m,"Cgroup memory current",mib(s.memory_current));row(m,"Memory hard limit",s.memory_limit==="max"?"None":s.memory_limit||"—");row(m,"CPU quota",s.cpu_limit?.startsWith("max ")?"None":s.cpu_limit||"—");row(m,"CPU total",numeric(s.cpu.usage_usec)?duration(s.cpu.usage_usec/1e6):"—");row(m,"Throttle events",num(s.cpu.nr_throttled));row(m,"OOM / OOM kills",num(s.memory_events.oom)+" / "+num(s.memory_events.oom_kill));row(m,"PIDs / limit",num(s.pids)+" / "+(s.pids_limit||"—"));row(i,"Data filesystem total",gib(s.disk?.total));row(i,"Data filesystem free",gib(s.disk?.free));table(i,["Device","Read","Written"],s.io.map(x=>[x.device,mib(x.read_bytes),mib(x.write_bytes)]));note(i,"Cumulative counters by reported block device. Stacked devices must not be summed as physical SSD writes.");note(m,"Docker restart count is not available inside this container without privileged Docker access.");heading(root,"Recent safe diagnostic events");const ev=card(root,"Latest upstream failures (max 40)");if(!d.events.length)note(ev,"No recorded upstream failures since process start.");else for(const x of [...d.events].reverse()){const item=el("div","event");add(item,el("time","",date(x.at)),el("span","warn",x.event));ev.append(item);}}
function renderSettings(root,d){const f=d.configuration,g=grid(root),a=card(g,"Effective feature flags"),b=card(g,"Runtime policies");for(const [k,v] of [["Catalog passthrough",f.catalog_passthrough],["Chinese/HK English metadata",f.chinese_english],["Verified year hint",f.chinese_year],["Final response cache",f.final_cache],["IMDb episode ratings",f.ratings],["Automatic IMDb refresh",f.refresh]])row(a,k,yes(v),v?"ok":"");row(b,"Watch State owner",f.watch_state_owner);row(b,"Upstream timeout",num(f.upstream_timeout_seconds)+"s");row(b,"Catalog enrichment limit",num(f.enrich_limit));row(b,"Catalog workers",num(f.enrich_workers));row(b,"Raw TTL",num(f.raw_ttl_seconds)+"s");row(b,"Final TTL ceiling",num(f.final_ttl_seconds)+"s");const c=card(root,"Build & access");row(c,"Version",d.version);row(c,"Deployed revision marker",d.revision||"—");row(c,"Core addon API","Existing /manifest.json, /meta, /catalog");row(c,"Administration","Private listener; authenticated source changes");const p=el("p","note");const l=el("a","text-link","GitHub repository and documentation");l.href="https://github.com/olivergiangvu/homedocker-metadata-bridge";l.target="_blank";l.rel="noopener noreferrer";p.append(l);c.append(p);note(c,"Private manifests, URLs, override contents and environment secrets are intentionally omitted.");}

let sourceState=null,sourceBusy=false,sourceMessage="",adminToken="",sourceDraft=null,endpointDraft=null;
function field(parent,label,value="",type="text",placeholder=""){
 const wrap=el("label","source-field");wrap.append(el("span","row-label",label));const inp=el("input");inp.type=type;inp.value=value;inp.placeholder=placeholder;inp.autocomplete="off";wrap.append(inp);parent.append(wrap);return inp;
}
function actionButton(parent,label,fn,cls=""){const b=el("button",cls,label);b.type="button";b.disabled=sourceBusy;b.addEventListener("click",fn);parent.append(b);return b;}
async function fetchSources(){
 const ctl=new AbortController(),timeout=setTimeout(()=>ctl.abort(),5000);
 try{const r=await fetch("api/sources",{cache:"no-store",credentials:"same-origin",signal:ctl.signal});if(!r.ok)throw Error("Source configuration unavailable");return await r.json();}
 finally{clearTimeout(timeout);}
}
async function loadSources(){
 if(sourceBusy)return;sourceBusy=true;sourceMessage="Loading source configuration…";
 try{sourceState=await fetchSources();sourceMessage="";}
 catch(e){sourceMessage=e.message;}finally{sourceBusy=false;if(page==="sources")renderSourcesPage();}
}
async function changeSource(payload){
 if(sourceBusy||!sourceState)return;
 if(!adminToken){sourceMessage="Enter the admin token first.";renderSourcesPage();return;}
 sourceBusy=true;sourceMessage=payload.action==="apply"?"Applying changes…":"Validating and saving draft…";renderSourcesPage();
 const ctl=new AbortController(),timeout=setTimeout(()=>ctl.abort(),25000);
 try{
  const r=await fetch("api/sources",{method:"POST",headers:{"Content-Type":"application/json","Authorization":"Bearer "+adminToken},body:JSON.stringify({...payload,revision:sourceState.revision}),signal:ctl.signal,credentials:"same-origin"});
  const v=await r.json();if(!r.ok)throw Error(v.error||"Source change rejected");
  if(payload.action==="apply"){
   const expected=sourceState.revision;
   sourceMessage="Restarting application; waiting for active configuration…";renderSourcesPage();
   let confirmed=false;
   for(let i=0;i<20;i++){
    await new Promise(resolve=>setTimeout(resolve,1500));
    try{sourceState=await fetchSources();}catch(e){continue;}
    if(sourceState.activation_error){sourceMessage="Activation failed. Previous active sources retained; review or discard the draft.";confirmed=true;break;}
    if(!sourceState.pending_restart&&sourceState.active_revision===expected&&!sourceState.applying){sourceMessage="Changes active. The addon manifest is regenerated at the same URL. Refresh its manifest in AIOStreams if required.";confirmed=true;break;}
   }
   if(!confirmed)sourceMessage="Activation not yet confirmed. Use Refresh to check the actual active sources.";
  }else{
   sourceState=v;
   if(["add","edit"].includes(payload.action))sourceDraft=null;
   if(payload.action==="manifest")endpointDraft=null;
   if(payload.action==="discard"){sourceDraft=null;endpointDraft=null;}
   sourceMessage=v.pending_restart?"Draft saved. Apply changes when ready.":"Saved.";
  }
 }catch(e){sourceMessage=e.name==="AbortError"?"Request timed out; reload source configuration before retrying.":e.message;}
 finally{clearTimeout(timeout);sourceBusy=false;if(page==="sources")renderSourcesPage();}
}
function openEditor(source=null,primary=false){
 sourceDraft={id:source?.id||null,primary,name:source?.name||"",url:""};sourceMessage="";renderSourcesPage();
 document.getElementById("source-editor")?.scrollIntoView({block:"nearest"});
}
function sourceEditor(parent){
 const draft=sourceDraft;
 const form=card(parent,draft.id?draft.primary?"Edit primary source":"Edit secondary source":"Add secondary source");form.id="source-editor";
 const name=field(form,"Name",draft.name);name.addEventListener("input",()=>draft.name=name.value);
 const url=field(form,draft.id?"Replacement manifest URL (optional)":"Manifest URL",draft.url,"password",draft.id?"Unchanged unless a new URL is entered":"https://provider.example/…/manifest.json");
 url.addEventListener("input",()=>draft.url=url.value);
 const hint=el("p","note");form.append(hint);
 note(form,draft.primary?"The primary cannot be removed. Changing its URL requires confirmation; Watch State is not migrated.":"New sources contribute catalog/search passthrough only. Existing SH2 retains verified enrichment. New origins require host approval.");
 const actions=el("div","source-actions");form.append(actions);
 actionButton(actions,"Cancel",()=>{sourceDraft=null;sourceMessage="";renderSourcesPage();});
 actionButton(actions,"Validate & save draft",()=>{
  const n=draft.name.trim(),u=draft.url.trim();
  if(!n||(!draft.id&&!u)){hint.textContent="Name and manifest URL are required.";return;}
  if(u){try{const parsed=new URL(u);if(!["http:","https:"].includes(parsed.protocol)||!parsed.pathname.endsWith("/manifest.json")||parsed.username||parsed.password||parsed.search||parsed.hash)throw Error();}catch(e){hint.textContent="Enter a valid HTTP(S) manifest URL ending in /manifest.json.";return;}}
  if(draft.primary&&u&&!window.confirm("Replace the primary metadata source? Watch State is not migrated."))return;
  changeSource({action:draft.id?"edit":"add",id:draft.id,name:n,url:u,confirm_primary:draft.primary});
 },"primary-action");
}
async function copyManifest(input,feedback){
 try{if(!navigator.clipboard)throw Error();await navigator.clipboard.writeText(input.value);feedback.textContent="Copied to clipboard.";}
 catch(e){input.focus();input.select();feedback.textContent="URL selected. Press ⌘C or Ctrl+C to copy.";}
}
function renderSourcesPage(){
 const root=$("content");root.replaceChildren();
 if(!sourceState){if(sourceMessage)root.append(el("p","source-message",sourceMessage));actionButton(root,"Load sources",loadSources);return;}
 const s=sourceState;
 const manifest=card(root,"Active addon manifest");
 const current=field(manifest,"Manifest URL",s.addon_manifest||"");current.readOnly=true;const feedback=el("p","note");
 const actions=el("div","source-actions");manifest.append(actions);
 if(s.addon_manifest)actionButton(actions,"Copy Manifest",()=>copyManifest(current,feedback),"primary-action");
 actionButton(actions,endpointDraft===null?"Endpoint settings":"Cancel settings",()=>{endpointDraft=endpointDraft===null?s.addon_manifest||"":null;renderSourcesPage();});
 manifest.append(feedback);
 note(manifest,s.manifest_configured?"The URL stays stable. The manifest content is generated from the active sources.":"Local addon endpoint only. Configure the reachable reverse-proxy URL before copying to another device.");
 if(endpointDraft!==null){
  const endpoint=field(manifest,"Reachable addon URL",endpointDraft,"url","https://your-addon-host:18453/manifest.json");
  endpoint.addEventListener("input",()=>endpointDraft=endpoint.value);
  actionButton(manifest,"Save endpoint",()=>changeSource({action:"manifest",url:endpointDraft.trim()}));
 }
 const auth=card(root,"Administrator access");const token=field(auth,"Admin token",adminToken,"password","Token from HomeDocker SSH");token.addEventListener("input",()=>{adminToken=token.value;});
 note(auth,"Only needed to change settings. Token stays in this tab; use the SSH tunnel for writes.");
 if(sourceMessage)root.append(el("p","source-message",sourceMessage));
 if(s.pending_restart||s.activation_error||s.applying){
  const pending=card(root,s.activation_error?"Activation failed — previous sources retained":s.applying?"Activation in progress":"Pending changes");
  note(pending,"Active primary: "+s.active_primary.name+". Active secondaries: "+(s.active_secondary.filter(x=>x.enabled).map(x=>x.name).join(", ")||"None")+". The draft is not yet serving requests.");
  const a=el("div","source-actions");pending.append(a);
  actionButton(a,"Apply changes",()=>{if(window.confirm("Apply the saved draft? The existing container briefly restarts; IMDb refresh must be idle."))changeSource({action:"apply"});},"primary-action");
  actionButton(a,"Discard draft",()=>{if(window.confirm("Discard all pending source changes?"))changeSource({action:"discard"});});
 }
 heading(root,"Primary source");const p=card(root,s.primary.name);row(p,"Role","Primary · required","ok");row(p,"Approved origin",s.primary.origin);row(p,"Manifest URL","Hidden");note(p,"Canonical source. Cannot be disabled or deleted.");
 actionButton(p,"Edit",()=>openEditor(s.primary,true));
 heading(root,"Secondary sources");const g=grid(root);
 for(const x of s.secondary){const c=card(g,x.name);row(c,"Role","Secondary");row(c,"Capability",x.capability);row(c,"Origin",x.origin);row(c,"Draft status",x.enabled?"Enabled":"Disabled",x.enabled?"ok":"");const a=el("div","source-actions");c.append(a);actionButton(a,"Edit",()=>openEditor(x));actionButton(a,x.enabled?"Disable":"Enable",()=>changeSource({action:"toggle",id:x.id,enabled:!x.enabled}));actionButton(a,"Delete",()=>{if(window.confirm("Remove "+x.name+" from the draft? It remains active until Apply."))changeSource({action:"delete",id:x.id});},"danger-action");}
 if(s.secondary.length<s.max_secondary)actionButton(root,"+ Add secondary source",()=>openEditor(),"primary-action");
 if(sourceDraft)sourceEditor(root);
 if(data&&!data.configuration.catalog_passthrough)note(root,"Catalog passthrough is disabled: generic secondary catalogs are not advertised.");
 note(root,"Sources are evaluated in configured order. Changes do not replace primary identity or episode IDs.");
}

let configState=null,configBusy=false,configMessage="",configTab=0,configEdits={},configSecrets={},configTests={},configAuthOpen=false;
function configDirty(){return Object.keys(configEdits).length+Object.keys(configSecrets).length;}
function configLocalReset(){configEdits={};configSecrets={};}
function configWritable(){return ["http://127.0.0.1:18124","http://localhost:18124"].includes(window.location.origin);}
function configCanWrite(){return configWritable()&&!!adminToken&&!configBusy;}
function configShort(v){return v?v.slice(0,10)+"…":"—";}
function configEdit(k,v){if(v===configState.draft[k])delete configEdits[k];else configEdits[k]=v;}
function configValues(){return {...configEdits,...configSecrets};}
const configGroups=[
 ["Rating engine",[
 ["EPISODE_RATINGS_ENABLED","Local IMDb episode ratings"],
 ["PROVIDER_RATINGS_ENABLED","On-demand provider ratings"],
 ["EPISODE_RATINGS_MIN_VOTES","IMDb minimum votes (index floor 20)"],
 ["IMDB_REFRESH_ENABLED","Automatic IMDb refresh"]]],
 ["Catalog & localization",[
 ["CATALOG_PASSTHROUGH_ENABLED","Catalog passthrough"],
 ["CHINESE_CATALOG_ENGLISH_META_ENABLED","Chinese/HK English metadata"],
 ["CHINESE_CATALOG_TITLE_YEAR_ENABLED","Verified year hint"],
 ["CATALOG_ENRICH_LIMIT","Catalog enrichment limit"],
 ["CATALOG_ENRICH_WORKERS","Catalog workers"]]],
 ["Cache & upstream",[
 ["FINAL_CACHE_ENABLED","Final response cache"],
 ["CACHE_ITEMS","Raw cache entries"],
 ["META_TTL_SECONDS","Raw metadata TTL (seconds)"],
 ["SEARCH_TTL_SECONDS","Catalog/search TTL (seconds)"],
 ["UPSTREAM_TIMEOUT","Upstream timeout (seconds)"]]]
];
async function configFetch(){
 const ctl=new AbortController(), timeout=setTimeout(()=>ctl.abort(),5000);
 try{const r=await fetch("api/config",{cache:"no-store",credentials:"same-origin",signal:ctl.signal});
 if(!r.ok)throw Error("Runtime configuration unavailable");return await r.json();}
 finally{clearTimeout(timeout);}
}
async function loadConfig(){
 if(configBusy)return;if(configDirty()&&!window.confirm("Discard unsaved local edits and reload settings?"))return;configLocalReset();configTests={};configBusy=true;configMessage="Loading configuration…";renderConfigPage();
 try{configState=await configFetch();configMessage="";}
 catch(e){configMessage=e.message;}finally{configBusy=false;if(page==="settings")renderConfigPage();}
}
async function configChange(payload){
 if(configBusy||!configState)return;
 if(!configCanWrite()){configMessage="Use the SSH tunnel and enter the administrator token.";renderConfigPage();return;}
 const expected=configState.revision;
 configBusy=true;configMessage="Validating configuration…";renderConfigPage();
 const ctl=new AbortController(),timeout=setTimeout(()=>ctl.abort(),25000);
 try{
  const r=await fetch("api/config",{method:"POST",headers:{"Content-Type":"application/json","Authorization":"Bearer "+adminToken},
   body:JSON.stringify({...payload,revision:expected}),signal:ctl.signal,credentials:"same-origin"});
  const v=await r.json();if(!r.ok)throw Error(v.error||"Configuration rejected");
  if(payload.action==="apply"){
   configMessage="Restarting application; checking active revision…";renderConfigPage();
   let confirmed=false;
   for(let i=0;i<25;i++){
    await new Promise(resolve=>setTimeout(resolve,1500));
    try{configState=await configFetch();}catch(e){continue;}
    if(configState.activation_error&&!configState.applying){configMessage="Activation failed; previous settings retained. Review or discard draft.";confirmed=true;break;}
    if(configState.active_revision===expected&&!configState.pending_restart&&configState.env_synced){configMessage="Settings active; private ENV synchronized.";confirmed=true;break;}
   }
   if(!confirmed)configMessage="Activation not confirmed. Reload to check actual state.";
  }else{
   configState=v;if(payload.action==="save"||payload.action==="discard"){configLocalReset();configTests={};}if(v.tested_provider)configTests[v.tested_provider]="Passed";configMessage=v.tested_provider?"Connection test passed: "+v.tested_provider:v.pending_restart?"Draft saved; Apply when ready.":"Settings unchanged / draft discarded.";
  }
 }catch(e){if(payload.action==="test")configTests[payload.provider]="Failed";configMessage=e.name==="AbortError"?"Request timed out; reload before retrying.":e.message;}
 finally{clearTimeout(timeout);configBusy=false;if(page==="settings")renderConfigPage();}
}
function renderConfigPage(){
 if(page!=="settings")return;
 const root=$("content");root.replaceChildren();
 if(!configState){if(configMessage)note(root,configMessage);actionButton(root,"Load configuration",loadConfig).disabled=configBusy;return;}
 const s=configState,writable=configWritable(),editable=configCanWrite()&&!s.applying;
 const access=el("div","config-access");
 const mode=el("span",writable&&adminToken?"access-pill ready":"access-pill",writable?(adminToken?"Admin token supplied":"Administrator locked"):"Viewer · read-only");
 const login=actionButton(access,writable?(adminToken?"Lock":"Unlock"):"Open admin access",()=>{
   if(!writable){configMessage="Open http://127.0.0.1:18124/ui/ through your existing SSH tunnel for write access.";configAuthOpen=true;}
   else if(adminToken){adminToken="";configLocalReset();configAuthOpen=false;}
   else configAuthOpen=!configAuthOpen;
   renderConfigPage();
 });login.disabled=configBusy;
 access.prepend(mode);root.append(access);
 if(configAuthOpen){
  const auth=card(root,"Administrator access");
  note(auth,"Use the existing SSH tunnel. LAN monitoring remains read-only. Token stays in this browser tab.");
  if(writable){const token=field(auth,"Admin token",adminToken,"password","Enter administrator token");
   actionButton(auth,"Continue",()=>{adminToken=token.value.trim();configAuthOpen=false;renderConfigPage();}).disabled=configBusy;
  }else{const link=el("a","text-link","Open loopback administrator console");link.href="http://127.0.0.1:18124/ui/";auth.append(link);}
 }
 const sync=card(root,"Configuration status","config-summary");
 const rev=row(sync,"Active revision",configShort(s.active_revision));rev.lastChild.title=s.active_revision;
 actionButton(sync,"Copy revision",async()=>{try{await navigator.clipboard.writeText(s.active_revision);configMessage="Revision copied.";}catch(e){configMessage="Active revision: "+s.active_revision;}renderConfigPage();}).disabled=configBusy;
 row(sync,"Generated runtime.env",s.env_synced?"Synchronized":"Not synchronized",s.env_synced?"ok":"warn");
 row(sync,"Saved draft",s.pending_restart?"Pending activation":"None",s.pending_restart?"warn":"");
 row(sync,"Activation",s.applying?"Applying":s.activation_error?"Previous settings retained":"Ready",s.activation_error?"warn":"");
 note(sync,"Persistent JSON is authoritative. Host .env is bootstrap only. Apply briefly restarts the service.");
 const tabs=el("div","config-tabs");tabs.setAttribute("role","group");tabs.setAttribute("aria-label","Configuration sections");
 const labels=["Ratings","Providers","Catalog","Cache & upstream","Runtime"];
 labels.forEach((label,i)=>{const b=actionButton(tabs,label,()=>{configTab=i;renderConfigPage();});b.setAttribute("aria-pressed",String(configTab===i));b.disabled=configBusy;});
 root.append(tabs);
 const panel=el("div","config-panel");root.append(panel);
 const groupIndex=({0:0,2:1,3:2})[configTab];
 const changed=(k,v)=>v!==s.active[k]||Object.prototype.hasOwnProperty.call(configEdits,k);
 const indicators=[];
 if(groupIndex!==undefined){
   const [group,entries]=configGroups[groupIndex],c=card(panel,group);
   for(const [k,label] of entries){
     const v=Object.prototype.hasOwnProperty.call(configEdits,k)?configEdits[k]:s.draft[k];
     const wrap=el("label","config-field"),left=el("div","config-label");
     left.append(el("span","",label));const marker=el("small","config-change",changed(k,v)?"Changed":"");left.append(marker);
     const input=el("input",typeof s.draft[k]==="boolean"?"config-switch":"config-number");
     input.type=typeof s.draft[k]==="boolean"?"checkbox":"number";input.disabled=!editable;
     if(input.type==="checkbox"){input.checked=v;input.setAttribute("role","switch");}
     else{input.min=s.bounds[k][0];input.max=s.bounds[k][1];input.step="1";input.required=true;input.value=String(v);note(left,"Allowed "+input.min+" – "+input.max);}
     const update=()=>{const val=input.type==="checkbox"?input.checked:input.value===""?null:Number(input.value);configEdit(k,val);marker.textContent=changed(k,val)?"Changed":"";updateActions();};
     input.addEventListener("input",update);add(wrap,left,input);c.append(wrap);
   }
   if(configTab===0)note(c,"Native ratings are preserved. Provider priority: IMDb → Trakt → TMDB.");
 }
 if(configTab===1){
   const c=card(panel,"Rating provider credentials");
   for(const [provider,key,label] of [["trakt","TRAKT_CLIENT_ID","Trakt Client ID"],["tmdb","TMDB_API_KEY","TMDB API key / token"]]){
     const p=el("div","config-provider");c.append(p);
     row(p,label,s.draft[key+"_CONFIGURED"]?"Configured":"Not configured",s.draft[key+"_CONFIGURED"]?"ok":"");
     row(p,"Connection test",configTests[provider]||"Not tested in this view",configTests[provider]==="Passed"?"ok":configTests[provider]==="Failed"?"warn":"");
     const val=configSecrets[key];const input=field(p,"Replacement credential",val||"","password","Leave blank to keep saved key");input.disabled=!editable;
     const clear=el("input","config-switch");clear.type="checkbox";clear.checked=val==="";clear.disabled=!editable;clear.setAttribute("role","switch");
     add(p,add(el("label","config-field"),el("span","","Clear stored credential"),clear));
     input.addEventListener("input",()=>{clear.checked=false;const v=input.value.trim().replace(/^Bearer /i,"");if(v)configSecrets[key]=v;else delete configSecrets[key];updateActions();});
     clear.addEventListener("change",()=>{input.value="";if(clear.checked)configSecrets[key]="";else delete configSecrets[key];updateActions();});
     const test=actionButton(p,"Test saved "+provider+" connection",()=>configChange({action:"test",provider}));
     test.disabled=!editable||!s.draft[key+"_CONFIGURED"];
   }
   note(c,"Tests use saved draft credentials, not unsaved replacement text. Save validates new keys. Keys are never returned by the API.");
 }
 if(configTab===4){if(data)renderSettings(panel,data);else note(panel,"Waiting for runtime snapshot.");}
 const bar=el("div","config-actionbar"),status=el("div","config-actionstatus"),buttons=el("div","source-actions");
 const msg=el("div","source-message",configMessage);msg.setAttribute("role","status");root.append(msg);
 const reset=actionButton(buttons,"Reset edits",()=>{configLocalReset();renderConfigPage();});
 const discard=actionButton(buttons,"Discard draft",()=>{if(window.confirm("Discard saved draft and local edits?"))configChange({action:"discard"});});
 const save=actionButton(buttons,"Save draft",()=>{
   for(const [k,v] of Object.entries(configEdits)){const bounds=s.bounds[k];if(bounds&&(!Number.isInteger(v)||v<bounds[0]||v>bounds[1])){msg.textContent="Check numeric field: "+k;return;}}
   configChange({action:"save",values:configValues()});
 },"primary-action");
 const apply=actionButton(buttons,"Apply changes",()=>{if(window.confirm("Apply saved settings and briefly restart? IMDb refresh must be idle."))configChange({action:"apply"});},"config-primary");
 function updateActions(){const n=configDirty();status.textContent=n?n+" unsaved change"+(n===1?"":"s"):s.pending_restart?"Saved draft ready to apply":"No unsaved changes";reset.disabled=configBusy||!n;discard.disabled=!editable||!s.pending_restart;save.disabled=!editable||!n;apply.disabled=!editable||!s.pending_restart||!!n;}
 add(bar,status,buttons);root.append(bar);updateActions();
}
const renderers={overview:renderOverview,providers:renderProviders,cache:renderCache,ratings:renderRatings,system:renderSystem,settings:renderSettings};
function render(){if(page==="sources"||page==="settings")return;if(!data)return;const root=$("content");root.replaceChildren();renderers[page](root,data);}
function setPage(p){if(p===page&&p==="settings")return;if(page==="settings"&&p!==page&&configDirty()){if(!window.confirm("Discard unsaved configuration edits and leave this page?"))return;configLocalReset();}page=p;for(const b of document.querySelectorAll("[data-page]")){if(b.dataset.page===p)b.setAttribute("aria-current","page");else b.removeAttribute("aria-current");}$("page-title").textContent=pages[p][0];$("page-subtitle").textContent=pages[p][1];if(p==="sources"){renderSourcesPage();loadSources();}else if(p==="settings"){renderConfigPage();loadConfig();}else render();}
function schedule(){clearTimeout(timer);if(!document.hidden)timer=setTimeout(load,failures?Math.min(60000,10000*2**Math.min(failures,3)):10000);}
async function load(){clearTimeout(timer);if(active||document.hidden)return;active=true;$("reload").disabled=true;const ctl=new AbortController(),timeout=setTimeout(()=>ctl.abort(),6000);try{const response=await fetch("api/status",{cache:"no-store",credentials:"same-origin",signal:ctl.signal});if(!response.ok)throw Error("Unavailable");const d=await response.json();if(!d.system||!d.cache||!d.providers)throw Error("Invalid snapshot");const n=d.system.cpu.usage_usec;
if(last&&d.uptime_seconds>=last.uptime&&d.timestamp>last.timestamp&&numeric(n)&&numeric(last.cpu)&&n>=last.cpu){cpu=(n-last.cpu)/(d.timestamp-last.timestamp)/10000;history.cpu.push(cpu);if(history.cpu.length>60)history.cpu.shift();}else cpu=null;
if(last&&d.uptime_seconds<last.uptime){history.cpu.length=0;history.ram.length=0;}
last={timestamp:d.timestamp,cpu:n,uptime:d.uptime_seconds};if(numeric(d.system.memory_working_set_estimate)){history.ram.push(d.system.memory_working_set_estimate/1048576);if(history.ram.length>60)history.ram.shift();}
data=d;render();failures=0;$("connection").textContent="● Live snapshot · auto-update every 10 seconds while visible";$("connection").className="connection";$("side-dot").className="dot ok";$("side-status").textContent="Connected · v"+d.version;$("updated").textContent="Updated "+date(d.timestamp);
}catch(e){failures++;$("connection").className="connection bad";$("connection").textContent=data?"Connection lost · showing last successful snapshot":"Monitoring unavailable · retrying";$("side-dot").className="dot bad";$("side-status").textContent="Disconnected";}finally{clearTimeout(timeout);active=false;$("reload").disabled=false;schedule();}}
document.querySelectorAll("[data-page]").forEach(b=>b.addEventListener("click",()=>setPage(b.dataset.page)));
$("reload").addEventListener("click",()=>page==="sources"?loadSources():page==="settings"?loadConfig():load());
// Auto deliberately removes the override: CSS tracks system changes live.
const themeKey="metadata-aggregator.theme";
const themeModes=["system","light","dark"];
function applyTheme(mode,persist=false){
    if(!themeModes.includes(mode))mode="system";
    const root=document.documentElement;
    if(mode==="system")delete root.dataset.theme;
    else root.dataset.theme=mode;
    $("theme").value=mode;
    if(persist){try{localStorage.setItem(themeKey,mode);}catch(e){/* storage unavailable */}}
}
let savedTheme="system";
try{savedTheme=localStorage.getItem(themeKey)||"system";}catch(e){/* storage unavailable */}
applyTheme(savedTheme);
$("theme").addEventListener("change",()=>applyTheme($("theme").value,true));
window.addEventListener("storage",e=>{if(e.key===themeKey||e.key===null)applyTheme(e.newValue||"system");});
document.addEventListener("visibilitychange",()=>{clearTimeout(timer);if(!document.hidden)load();});
load();
