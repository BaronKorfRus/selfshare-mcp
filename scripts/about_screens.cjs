// Run with playwright-core in NODE_PATH. All requests are intercepted with demo data.
const { chromium } = require("playwright-core");
const { writeFileSync } = require("node:fs");
const path = require("node:path");
const root = path.join(__dirname, "../share");
const base = "https://demo.test/admin/";
const day = n => new Date(Date.UTC(2026, 8, 18 + n, 9)).toISOString();
const titles = ["Атлас маршрутов", "Отчёт за лето", "Студия Форма", "План запуска", "Лекторий", "Путеводитель", "Библиотека иконок", "Каталог выставки"];
const recordings = ["Прогулка по карте", "Месяц в цифрах", "Новый стиль"];
const publications = titles.map((title, i) => {
  const end = [25, 4, 17, 15, 11, 6, -2, 10][i];
  const state = end > 0 ? "active" : "expired";
  const daily = Object.fromEntries(Array.from({ length: 30 }, (_, j) =>
    [day(-j).slice(0, 10), (j > 30 - end || j < -end) ? 0 : Math.round((9-i) * (1.3 + Math.sin(j * 2.4 + i/2)))]));
  const visits = Object.values(daily).reduce((a,b) => a+b);
  return {title, id: String(i), created_at: day(-i), state, daily,
    main_file: ["index.html","summer.pdf","index.html","plan.xlsx","index.html","guide.pdf","icons.zip","slides.pptx"][i],
    size: [3.3,1.2,5.6,0.35,2.4,8.7,22,6.1][i]*1048576,
    links: [{id: String(i), available: true, visits, unique_visitors: Math.ceil(visits*.7),
      active_until: day(end), retention_until: day(end+30), state}]};
});
const videos = recordings.map((title,i) => ({title, video_id: String(i), created_at: day(-i),
  state:"ready", source:["macshot","browser","mcp"][i], duration:[324,167,475][i],
  size: [86,40,118][i]*1048576, versions_size:[138,92,210][i]*1048576,
  hearts: [27,11,34][i], requests:[], links:[{status:"active",expires_at:day(180-i),url:base}]}));

function demoCover(i, video) {
  const [bg,ink,accent] = [["#d6ecdf","#083f3b","#f89d66"],["#14274b","#f0f3ff","#76c2fc"],
    ["#ffe0c9","#501e27","#f95838"],["#cbd8ff","#243584","#809af9"],
    ["#efe1ff","#533372","#ac85ea"],["#fbd99d","#563a1c","#da8225"]][i%6];
  const art = [
    '<path d="M470 630L800 180L1120 630 M800 630L1150 245L1500 630"/>',
    Array.from({length:6},(_,j)=>'<rect rx="16" x="'+(660+j*87)+'" y="'+[404,323,375,206,254,123][j]+'" width="62" height="580"/>').join(""),
    '<path d="M720 630V370A225 225 0 0 1 1170 370V630H1040V370A95 95 0 0 0 850 370V630Z"/>'
  ][i%3];
  return `<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630">
    <rect width="100%" height="100%" fill="${bg}"/>
    <circle cx="932" cy="248" r="152" fill="${accent}"/>
    <g fill="${ink}">${art}</g>
    <g font-family="Arial" fill="${ink}">
    <text x="64" y="91" font-size="29" letter-spacing="5">0${i+1}  /  ${video?"ВИДЕО":"ПРОЕКТ"}</text>
    ${(video?recordings:titles)[i].split(/ (?=[^ ]+$)/).map((w,j)=>`<text x="60" y="${290+j*92}" font-weight="bold" font-size="70">${w}</text>`).join("")}
    </g></svg>`;
}

(async()=>{
  const browser = await chromium.launch({channel:"chrome"});
  try {
    const p = await browser.newPage({viewport:{width:1296,height:840},deviceScaleFactor:1.5,locale:"ru-RU"});
    await p.clock.setFixedTime(new Date(day(0)));
    await p.route("**/*",route=>{
      const url = new URL(route.request().url());
      if (!url.href.startsWith(base)) return route.abort();
      const name=url.pathname.slice(7);
      if (!name || name.startsWith("assets/"))
        return route.fulfill({path:path.join(root,"owner_ui",name?path.basename(name):"index.html")});
      if (name==="api/catalog") return route.fulfill({json:{publications,video_enabled:true,public_view:true,tracking_since:day(-60),quota:5*1024**3}});
      if (name==="api/requests") return route.fulfill({json:{requests:[]}});
      if (name==="api/video") return route.fulfill({json:{videos,browser_upload:true,usage:{count:3,duration:966,size:244*1048576,versions_size:440*1048576}}});
      if (name.includes("preview/")) return route.fulfill({contentType:"image/svg+xml",body:demoCover(+name.split("/").pop(),name.includes("video-"))});
      return route.abort();
    });
    const cdp=await p.context().newCDPSession(p);
    for(const [name,hash] of Object.entries({catalog:"list",upload:"list",tiles:"tiles",videos:"video",stats:"stats"})){
      await p.goto(base+"#"+hash);
      await p.reload();
      await p.locator(".desk").waitFor();
      if(name==="upload"){
        await p.locator('[data-command="publish"]').click();
        await p.locator("#publication-title").fill("Программа лектория");
        await p.locator('#modal input[type="file"]').first().setInputFiles({name:"program.pdf",mimeType:"application/pdf",buffer:Buffer.from("demo")});
      }
      if(name==="tiles") await p.evaluate(()=>localStorage.setItem("share-view","tiles"));
      if(name==="videos") await p.locator(".poster img").first().waitFor();
      await p.evaluate(async()=>{ await document.fonts.ready; await Promise.all([...document.images].map(img=>img.decode())); });
      await p.mouse.move(0,0);
      await p.waitForTimeout(350);
      const {data}=await cdp.send("Page.captureScreenshot",{format:"webp",quality:94,clip:{x:0,y:0,width:1296,height:840,scale:1.5}});
      writeFileSync(path.join(root,"about_ui",name+".webp"),Buffer.from(data,"base64"));
    }
  } finally {await browser.close();}
})();
