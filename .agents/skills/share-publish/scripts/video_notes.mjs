/** Local worker. Input is a seekable MP4 on stdin, output is private JSON. */
import { spawn } from "node:child_process";
import { pathToFileURL } from "node:url";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { existsSync, globSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";

const home = homedir();
const env = { HOME: home, PATH: process.env.PATH, LANG: "en_US.UTF-8" };
if (process.platform === "win32") Object.assign(env, {SystemRoot:process.env.SystemRoot, USERPROFILE:home});
const runtime = join(home, ".local", "share", "selfshare-notes");
let child;
process.once("SIGTERM", () => {child?.kill();process.exit(1)});

function models() {
  const root = join(home, ".cache", "huggingface", "hub");
  const config = join(home, "Library", "Application Support", "com.pais.handy", "settings_store.json");
  let settings = "";
  if (existsSync(config)) settings = readFileSync(config, "utf8");
  const files = globSync("models--handy-computer--gigaam*/snapshots/*/*.gguf", {cwd:root});
  files.sort((a,b)=>Number(settings.includes(b.split(/[\\/]/).pop()))-Number(settings.includes(a.split(/[\\/]/).pop())));
  return [process.env.SHARE_ASR_MODEL, ...files.map(f=>join(root,f))].filter(Boolean);
}
async function load() {
  const {TranscribeModel} = await import(pathToFileURL(join(runtime,"node_modules","transcribe-cpp","dist","index.js")));
  for (const candidate of models()) {
    try { return await TranscribeModel.load(candidate) } catch { /* incomplete or incompatible */ }
  }
  throw Error("model");
}
async function recognize() {
  const model = await load();
  // Read the original seekable descriptor. macOS can deny reopening /dev/fd/0
  // for files in protected folders even when the inherited handle is readable.
  const input = process.platform === "win32"
    ? ["-protocol_whitelist","file","-i",process.argv[3]]
    : ["-protocol_whitelist","fd","-fd","0","-i","fd:"];
  const ff = child = spawn("ffmpeg", ["-nostdin","-loglevel","quiet","-f","mov",...input,
    "-vn","-ac","1","-ar","16000","-f","f32le","pipe:1"],
    {env, stdio:[0,"pipe","ignore"],timeout:1800000});
  const done = new Promise(resolve=>{ff.on("error",()=>resolve(false));ff.on("close",c=>resolve(c===0))});
  const rows = [];
  let buf = Buffer.alloc(0), offset = 0;
  async function segment(last) {
    const pcm = new Float32Array(buf.buffer,buf.byteOffset,Math.floor(buf.length/4));
    let end=pcm.length;
    if (!last) {
      // Prefer a quiet 300 ms window between 10 and 17 seconds.
      let min=Infinity;
      for(let j=160000;j<272000;j+=800) {
        let power=0;
        for(let k=j-2400;k<j+2400;k++) power+=pcm[k]*pcm[k];
        if(power<=min){end=j;min=power}
      }
    }
    if(end>=1600){
      const result=await model.transcribe(pcm.slice(0,end),{});
      const text=result.text.trim().replace(/\s+/gu," ");
      if(text) rows.push({start:offset/16000,text});
    }
    offset+=end;
    buf=buf.subarray(end*4);
  }
  try {
    for await(const part of ff.stdout) {
      buf=Buffer.concat([buf,part]);
      while(buf.length>=18*64000) await segment(false);
    }
    if(!await done) throw Error("audio");
    if(buf.length) await segment(true);
    if(!rows.length) throw Error("silent");
    return rows;
  } finally {ff.kill();model.dispose()}
}

const string={type:"string"},start={type:"number"};
const object=properties=>({type:"object",properties,required:Object.keys(properties),additionalProperties:false});
const list=fields=>({type:"array",items:object(fields)});
const schema=object({title:string,topic:string,description:string,main_point:string,
  summary:list({start,heading:string,text:string}),transcript:list({start,text:string})});
const prompt=readFileSync(new URL("./video_prompt.txt",import.meta.url),"utf8");

async function edit(rows, dir) {
  const worker=child=spawn("codex",["exec","--ephemeral","--ignore-user-config","--ignore-rules",
    "--skip-git-repo-check","--sandbox","read-only","--disable","shell_tool","--disable","apps",
    "--disable","hooks","--disable","multi_agent","-c",'web_search="disabled"',
    "-c",'model_reasoning_effort="low"', "--output-schema",join(dir,"schema.json"),"-"],
    {cwd:dir,env,stdio:["pipe","pipe","ignore"],timeout:480000});
  const done=new Promise(resolve=>{worker.on("error",()=>resolve(false));worker.on("close",c=>resolve(c===0))});
  worker.stdin.on("error",()=>{});
  worker.stdin.end(prompt+"\n"+JSON.stringify(rows));
  let output="";
  worker.stdout.setEncoding("utf8");
  for await(const part of worker.stdout) {
    output+=part;
    if(output.length>400000) {worker.kill();throw Error("size")}
  }
  if(!await done) throw Error("editor");
  const n=JSON.parse(output);
  const starts=new Set(rows.map(r=>r.start));
  for (const items of [n.summary,n.transcript]) {
    if(!items.length||items.some((x,i)=>!starts.has(x.start)||(i&&items[i-1].start>=x.start))) throw Error("time");
  }
  return n;
}
async function prepare(rows) {
  const dir=mkdtempSync(join(tmpdir(),"share-editor-"));
  try {
    writeFileSync(join(dir,"schema.json"),JSON.stringify(schema),{mode:0o600});
    const chunks=[];
    for(let i=0;i<rows.length;i+=40) chunks.push(await edit(rows.slice(i,i+40),dir));
    if(chunks.length===1) return chunks[0];
    const digest=chunks.flatMap(n=>n.summary.map(({start,heading,text})=>({start,text:heading+". "+text})));
    const overall=await edit(digest,dir);
    overall.transcript=chunks.flatMap(n=>n.transcript);
    return overall;
  } finally {rmSync(join(dir,"schema.json")); (await import("node:fs")).rmdirSync(dir)}
}
try {
  const rows=await recognize();
  if(process.argv[2]==="--transcribe") process.stdout.write(JSON.stringify(rows));
  else if(process.argv[2]==="--edit") process.stdout.write(JSON.stringify(await prepare(rows)));
  else throw Error("mode");
} catch {process.stderr.write("Локальная обработка не завершена. Проверьте модель, ffmpeg и Codex.\n");process.exitCode=1}
