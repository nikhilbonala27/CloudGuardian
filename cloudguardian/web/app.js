"use strict";
const $ = id => document.getElementById(id);
let report = null, selected = null, filter = "all", activeSource = "demo";
function node(tag, cls, content) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (content !== undefined) el.textContent = String(content);
  return el;
}
function status(d) {
  if (d.patch) return ["opportunity", "Opportunity"];
  if (d.containers.some(c => c.resources.some(r => r.status === "review"))) return ["review", "Needs review"];
  return ["right-sized", "Right-sized"];
}
function badge(kind, label) { return node("span", "tag " + kind, label); }
function key(d) { return d.namespace + "/" + d.name; }
function number(x, digits=1) { return x == null ? "—" : Number(x).toLocaleString("en-US", {maximumFractionDigits:digits}); }
function save(filename, contents, type) {
  const url = URL.createObjectURL(new Blob([contents], {type}));
  const link = document.createElement("a"); link.href = url; link.download = filename; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function showNotice(text, error=false) { $("notice").textContent = text; $("notice").classList.toggle("error", error); }
async function request(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Request failed.");
  return data;
}
async function runScan() {
  const source = $("source").value;
  $("scan").disabled = true; $("source").disabled = true; $("download-report").disabled = true; $("ask").disabled = true;
  showNotice(source === "live" ? "Reading cluster inventory and Prometheus. This can take a few minutes." : "Analyzing synthetic telemetry…");
  try {
    const result = await request("/api/scan?source=" + encodeURIComponent(source));
    report = result; activeSource = source; selected = result.deployments.find(d => d.patch) || result.deployments[0] || null;
    const s = result.summary;
    $("deployments").textContent = s.deployments;
    $("opportunities").textContent = s.opportunities;
    $("cpu").textContent = number(s.cpu_savings_cores, 3) + " cores";
    $("memory").textContent = number(s.memory_savings_gib, 3) + " GiB";
    $("window").textContent = number(result.window_hours) + "-hour observation window";
    showNotice(result.warnings.join(" ") || "Scan complete. All suggestions are read-only drafts.");
    renderRows(); renderDetails();
  } catch (error) {
    showNotice(error.message + (report ? " Previous scan remains visible." : ""), true);
    $("source").value = activeSource;
  } finally {
    $("scan").disabled = false; $("source").disabled = false; $("download-report").disabled = !report; $("ask").disabled = !report;
  }
}
function renderRows() {
  const tbody = $("rows"); tbody.replaceChildren();
  if (!report) return;
  const matching = report.deployments.filter(d => filter === "all" || status(d)[0] === filter);
  if (!matching.length) { const row=node("tr");const td=node("td","empty","No matching deployments.");td.colSpan=4;row.append(td);tbody.append(row);return; }
  matching.forEach(d => {
    const tr=node("tr");
    tr.tabIndex=0;tr.setAttribute("aria-label", "Inspect " + key(d));
    if (selected && key(selected)===key(d)) tr.className="selected";
    const name=node("td");name.append(node("span","workload-name",d.name),node("span","namespace",d.namespace + " · " + d.replicas + " replicas"));
    const state=node("td");state.append(badge(...status(d)));
    tr.append(name,state,node("td",d.cpu_savings_m?"positive":"",d.cpu_savings_m?number(d.cpu_savings_m,0)+"m":"—"),
      node("td",d.memory_savings_mib?"positive":"",d.memory_savings_mib?number(d.memory_savings_mib,0)+"Mi":"—"));
    const choose=()=>{selected=d;renderRows();renderDetails();};
    tr.addEventListener("click",choose);tr.addEventListener("keydown",e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();choose();}});
    tbody.append(tr);
  });
}
function renderDetails() {
  const root=$("details");root.replaceChildren();$("detail-status").replaceChildren();
  if(!selected){$("detail-title").textContent="Deployment details";$("detail-meta").textContent="No deployment selected";return;}
  const d=selected;
  $("detail-title").textContent=d.name;
  $("detail-meta").textContent=d.namespace+" · "+d.replicas+" replicas"+(d.hpa_present?" · HPA configured":"");
  $("detail-status").append(badge(...status(d)));
  d.notes.forEach(n=>root.append(node("div","note",n)));
  d.containers.forEach(c=>c.resources.forEach(r=>{
    const unit=r.resource==="cpu"?"m":"Mi", label=r.resource==="cpu"?"CPU":"Memory";
    const item=node("div","resource");
    const top=node("div","resource-top");top.append(node("span","resource-title",c.container+" · "+label),badge(r.status,r.status==="opportunity"?"Reduce request":r.status==="review"?"Review":"No change"));
    const value=node("div","resource-value",r.request==null?"No explicit request":number(r.request)+unit);
    if(r.proposed!==null)value.append(node("span","arrow","→"),node("span","positive",number(r.proposed)+unit));
    const meta=node("div","resource-meta");meta.append(node("span","","Peak "+number(r.peak)+(r.peak==null?"":unit)+" · p95 "+number(r.p95)+(r.p95==null?"":unit)),node("span","",Math.round(r.coverage*100)+"% coverage"));
    const bar=node("div","bar"); const fill=node("span");fill.style.width=Math.min(100,Math.max(0,r.request>0&&r.peak!=null?r.peak/r.request*100:0))+"%";bar.append(fill);
    item.append(top,value,meta,bar,node("div","reason",r.reasons.join(" ")));root.append(item);
  }));
  if(d.patch){
    const patch=node("div","patch"),head=node("div","patch-head");
    const download=node("button","secondary small","Download YAML");
    download.addEventListener("click",()=>save(d.namespace+"__"+d.name+".yaml",d.patch,"text/yaml"));
    head.append(node("span","","Proposed strategic-merge patch"),download);
    patch.append(head,node("pre","",d.patch),node("div","patch-note","Draft only. No cluster mutation performed. Existing limits remain unchanged."));root.append(patch);
  }else{root.append(node("div","empty","No request reduction recommended for this deployment."));}
}
$("scan").addEventListener("click",runScan);
$("download-report").addEventListener("click",()=>{if(report)save("cloudguardian-report.json",JSON.stringify(report,null,2),"application/json");});
document.querySelectorAll(".filter").forEach(b=>b.addEventListener("click",()=>{filter=b.dataset.filter;document.querySelectorAll(".filter").forEach(x=>x.classList.toggle("active",x===b));renderRows();}));
let investigationRunning=false;
$("planner").addEventListener("change",()=>{
  const mode=$("planner").value;
  $("mode-help").textContent=mode==="scripted"
      ?"The scripted mode demonstrates the real LangGraph + MCP workflow without a model. It is not AI."
      :"The local model plans and chooses tools. Start Ollama, pull a tool-capable model, and set CG_ENABLE_OLLAMA=1 before starting CloudGuardian.";
});
function traceEntry(entry) {
  const root=$("agent-trace");
  if(root.querySelector(".empty"))root.replaceChildren();
  const row=node("details","trace-entry");
  const summary=node("summary","trace-summary");
  const mark=node("span","trace-mark "+(entry.ok?"done":"failed"),entry.ok?"✓":"!");
  const info=node("div","trace-info");info.append(node("strong","",entry.tool),node("small","",entry.arguments?.deployment||"Cluster inventory"));
  summary.append(mark,info,node("span","trace-time",number(entry.duration_ms)+" ms"));
  const pre=node("pre","trace-data",JSON.stringify(entry.result,null,2));
  row.append(summary,pre);root.append(row);
  $("trace-count").textContent=entry.step+" calls";
}
function renderAgentResult(result){
  $("result-mode").textContent=result.planner==="ollama"?"Local LLM":"Scripted fixture · no AI";
  const root=$("agent-result");root.replaceChildren();
  const m=result.metrics,c=result.coverage;
  const stats=node("div","agent-metrics");
  [["Validated",c.validated+" / "+c.discovered],["CPU capacity",number(m.verified_cpu_cores,3)+" cores"],
   ["Memory capacity",number(m.verified_memory_gib,3)+" GiB"],["Tool errors",m.tool_errors]].forEach(([label,value])=>{
    const box=node("div","agent-metric");box.append(node("span","",label),node("strong","",value));stats.append(box);
  });
  root.append(stats);
  root.append(node("p","result-footnote","Validated coverage is relative to discovered inventory; a targeted goal need not inspect every deployment. Capacity reductions are not guaranteed bill savings."));
  for(const [deployment,validation] of Object.entries(result.validated_findings)){
    const item=node("div","verified-item");const head=node("div","verified-head");
    head.append(node("strong","",deployment),badge(validation.patch_available?"opportunity":"review",validation.patch_available?"Validated reduction":"No reduction"));
    item.append(head);
    if(validation.changes.length){
      for(const change of validation.changes){
        const unit=change.resource==="cpu"?"m":"Mi";
        item.append(node("p","verified-change",change.container+" · "+change.resource+" · "+number(change.request)+unit+" → "+number(change.proposed)+unit));
      }
    }else{
      const reasons=validation.finding.containers.flatMap(c=>c.resources.flatMap(r=>r.reasons));
      item.append(node("p","result-footnote",[...new Set(reasons)].join(" ")));
    }
    const patch=result.verified_patches[deployment];
    if(patch){
      const details=node("details","verified-patch");
      details.append(node("summary","","Validated YAML draft"),node("pre","trace-data",patch));
      const button=node("button","secondary small","Download YAML");button.addEventListener("click",()=>save(deployment.replace("/","__")+".yaml",patch,"text/yaml"));
      item.append(button,details);
    }
    root.append(item);
  }
  if(!Object.keys(result.validated_findings).length)root.append(node("p","empty","No validated recommendations were produced. Review the trace and errors."));
  const exportButton=node("button","secondary small","Export investigation JSON");
  exportButton.addEventListener("click",()=>save("cloudguardian-investigation.json",JSON.stringify(result,null,2),"application/json"));root.append(exportButton);
  $("answer").replaceChildren();
  const heading=node("h3","",result.planner==="ollama"?"Model explanation · advisory":"Scripted workflow summary · no AI");
  $("answer").append(heading,node("p","",result.answer));
  if(result.status!=="model_finished") $("answer").append(node("p","note","Investigation status: "+result.status+". Only verified results above are authoritative."));
}
$("ask-form").addEventListener("submit",async e=>{
  e.preventDefault();if(investigationRunning)return;
  const goal=$("question").value.trim(),planner=$("planner").value;
  if(!goal)return;
  investigationRunning=true;
  $("ask").disabled=true;$("scan").disabled=true;$("source").disabled=true;$("planner").disabled=true;
  $("agent-plan").hidden=true;$("agent-trace").replaceChildren();$("trace-count").textContent="0 calls";
  $("agent-result").replaceChildren(node("p","empty","Waiting for validated results…"));
  $("answer").replaceChildren();$("result-mode").textContent="";
  $("agent-status").textContent="Starting LangGraph investigation with "+activeSource+" data…";
  try{
    const response=await fetch("/api/investigate/stream",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({goal,source:activeSource,planner})});
    if(!response.ok){
      const error=await response.json();throw new Error(typeof error.detail==="string"?error.detail:"Investigation failed.");
    }
    const reader=response.body.getReader(),decoder=new TextDecoder();
    let buffer="",finished=false;
    function handle(event){
      if(event.type==="phase"){
        $("agent-status").textContent=event.phase==="tool"?"Calling "+event.tool+" via MCP…":
          event.phase==="reasoning"?"Selecting tools · turn "+event.turn+"…":"Planning investigation…";
      }else if(event.type==="plan"){
        $("agent-plan").hidden=false;$("plan-text").textContent=event.plan;
      }else if(event.type==="tool_result"){
        traceEntry(event.entry);
      }else if(event.type==="final"){
        finished=true;
        renderAgentResult(event.result);
        $("agent-status").textContent="Investigation "+(event.result.status==="model_finished"?"finished":event.result.status)+
          " · "+event.result.metrics.tool_calls+" tool calls · "+number(event.result.metrics.elapsed_ms/1000,2)+"s · "+event.result.source+" data";
      }else if(event.type==="error"){throw new Error(event.message);}
    }
    try{
      while(true){
        const {done,value}=await reader.read();
        if(done)break;
        buffer+=decoder.decode(value,{stream:true});
        const lines=buffer.split("\n");buffer=lines.pop();
        for(const line of lines)if(line.trim())handle(JSON.parse(line));
      }
      if(buffer.trim())handle(JSON.parse(buffer));
      if(!finished)throw new Error("Stream ended before results were received.");
    }finally{reader.releaseLock();}
  }catch(error){
    $("agent-status").textContent="Investigation error: "+error.message;
  }finally{
    investigationRunning=false;$("ask").disabled=!report;$("scan").disabled=false;$("source").disabled=false;$("planner").disabled=false;
  }
});
runScan();
