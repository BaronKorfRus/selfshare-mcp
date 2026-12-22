// NODE_PATH=<directory containing playwright-core> node tests/video_ui.cjs [screenshot directory]
const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const root = path.join(__dirname, "../share");
const output = process.argv[2];
const owner = "https://share.test";
const removals = [];
const fixture = {
  job_id: "upload",
  video_id: "sample",
  title: "Знакомство с кабинетом",
  state: "ready",
  source: "browser",
  size: 19450123,
  versions_size: 44800000,
  duration: 136,
  created_at: "2026-12-16T08:30:00Z",
  hearts: 18,
  requests: [],
  links: [
    {
      link_id: "first",
      status: "active",
      expires_at: "2027-06-16T08:30:00Z",
      url: owner + "/v/sample",
    },
  ],
};
const daily = Array.from({ length: 7 }, (_, i) => ({
  date: "2026-12-" + (10 + i),
  entries: i + 6,
  starts: [3, 5, 4, 8, 7, 9, 10][i],
  completions: i + 1,
  seconds: 340,
}));
const iframe = `<!doctype html><meta charset="utf-8"><style>body{display:grid;place-items:center;margin:0;height:100vh;background:linear-gradient(125deg,#203454,#485bc6);color:white;font:16px system-ui}center{display:grid;gap:12px}b{font-size:36px}</style><center><b>▶</b>Демо плеера</center><script>
const uid="stub";
const send=type=>parent.postMessage({type,uid},"${owner}");
send("@_IFRAME_PING");
onmessage=e=>{
 if(e.data.type==="@_IFRAME_PING")send("@_IFRAME_PING");
 if(e.data.type==="@_IFRAME_HOST_READY"){
 const {port1,port2}=new MessageChannel();
 port1.onmessage=({data})=>{
   if(data.type==="KINESCOPE_PLAYER_CALL_METHOD" && data.playerId===e.data.data.playerId &&
      data.method==="seekTo") document.body.dataset.seek=data.params[0];
 };
 parent.postMessage({type:"@_IFRAME_CLIENT_READY",uid,data:{}}, "${owner}",[port2]);
 for(const type of ["playing","timeupdate"])port1.postMessage({type:"@@_KINESCOPE_PLAYER_EVENT",playerId:e.data.data.playerId,event:{type,data:{currentTime:1}}});
 }
};
</script>`;
(async () => {
  const browser = await chromium.launch({ channel: "chrome" });
  try {
    const p = await browser.newPage();
    p.setDefaultTimeout(2500);
    const errors = [],
      events = [];
    p.on("pageerror", (err) => errors.push(err.message));
    let beginnings = 0,
      finished = 0,
      offset = 0;
    let publicView = false, privatePlay = false;
    let state = "waiting",
      liked = false, annotated = false;
    await p.context().route("**/*", (route) => {
      const req = route.request(),
        url = new URL(req.url()),
        key = url.pathname;
      const json = (data) => route.fulfill({ json: data });
      if (url.origin === "https://kinescope.io") {
        assert.equal(req.headers().referer, owner + "/");
        return route.fulfill({ contentType: "text/html", body: iframe });
      }
      if (url.origin === "https://uploader.kinescope.io") {
        const headers = {
          "Access-Control-Allow-Origin": owner,
          "Access-Control-Expose-Headers": "Upload-Offset",
          "Access-Control-Allow-Methods": "PATCH,HEAD",
          "Access-Control-Allow-Headers":
            "Tus-Resumable,Content-Type,Upload-Offset",
        };
        if (req.method() === "PATCH") {
          assert.equal(req.headers()["upload-offset"], String(offset));
          assert.equal(req.headers().referer, undefined);
          if (!offset) {
            offset = 4;
            return route.abort();
          }
          offset += req.postDataBuffer().length;
        }
        return route.fulfill({
          status: 204,
          headers: { ...headers, "Upload-Offset": String(offset) },
        });
      }
      if (url.origin !== owner) return route.abort();
      if (key === "/admin/")
        return route.fulfill({ path: path.join(root, "owner_ui/index.html") });
      if (key.startsWith("/admin/assets/") || key.startsWith("/video-ui/"))
        return route.fulfill({
          path: path.join(
            root,
            key.startsWith("/admin") ? "owner_ui" : "video_ui",
            path.basename(key),
          ),
        });
      if (key === "/admin/api/catalog")
        return json({
          public_view: publicView, video_enabled: true, quota: 1e9, tracking_since: "2026-01-01",
          publications: [{
            title: "План команды на весну — сроки, участники и задачи по проекту", id: "demo", main_file: "index.html",
            size: 512, state: "active", created_at: fixture.created_at, daily: {},
            links: [{ id: "private", state: "active", available: true, visits: 0,
              unique_visitors: 0, active_until: "2030-01-01", retention_until: "2030-02-01" }],
          }],
        });
      if (key === "/admin/open/private")
        return route.fulfill({ status: 302, headers: { location: owner + "/s/demo/" } });
      if (key === "/admin/view/private/" || key === "/s/demo/")
        return route.fulfill({ contentType: "text/html; charset=utf-8", body: "<h1>Материал</h1>" });
      if (key === "/admin/api/requests") return json({ requests: [] });
      if (key === "/admin/api/video-preview/sample")
        return route.fulfill({ contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630"><rect width="100%" height="100%" fill="#468"/></svg>' });
      if (key === "/admin/api/video") {
        const a = req.postDataJSON();
        if (a.action === "watch") {
          assert.equal(a.video_id, fixture.video_id);
          return json({ embed_id: "example" });
        }
        if (a.action === "delete") {
          removals.push(a);
          return json({ ok: true });
        }
        if (a.action === "begin") {
          beginnings++;
          return json({ job_id: "upload" });
        }
        if (a.action === "ticket")
          return json({
            upload_url:
              "https://uploader.kinescope.io/v2/upload/00000000-0000-0000-0000-000000000000",
          });
        if (a.action === "finish") {
          finished++;
          return json({ state: "processing" });
        }
        if (a.action === "analytics")
          return json({views:4, unique_views:3, player_loads:5, watch_time:63, top:{devices:[{name:"Desktop",views:4}]}});
        if (a.action === "stats")
          return json({
            daily,
            progress: {mean:77.5, count:1, recent:[{percent:77.5,position:106}]},
            entries: 63,
            starts: 46,
            completions: 28,
            seconds: 2380,
            buffers: 4,
            qualities: { "720p": 27 },
          });
        if (a.action === "list")
          return json({
            browser_upload: true,
            videos: [
              fixture,
              {
                ...fixture,
                title: "Запись экрана",
                state: "processing",
                links: [],
                duration: 0,
                versions_size: null,
                hearts: 0,
              },
            ],
            usage: {
              count: 2,
              size: 38900246,
              versions_size: 44800000,
              duration: 136,
            },
          });
      }
      if (key === "/v/sample") {
        if (req.method() === "GET")
          return route.fulfill({
            contentType: "text/html",
            body: fs
              .readFileSync(path.join(root, "templates/video.html"), "utf8")
              .replaceAll("{{ 'embedded' if embedded else 'standalone' }}", "standalone")
              .replaceAll("{% if not embedded %}", "")
              .replaceAll("{% endif %}", "")
              .replaceAll('{% include "project_badge.html" %}', fs.readFileSync(path.join(root, "templates/project_badge.html"), "utf8"))
              .replaceAll("{{ social_tags }}", "")
              .replaceAll("{{ title }}", fixture.title)
              .replaceAll("{{ state }}", state),
          });
        const a = req.postDataJSON();
        assert.equal(req.headers().origin, owner);
        assert.equal(req.headers().referer, undefined);
        if (state === "waiting") return json({ state });
        if (annotated && a.action === "poll" && a.notes_revision==="") {
          return json({state,embed_id:"example",liked,hearts:18,created:1700000000,duration:136,
            notes_revision:"v1",notes:{title:"Пример",topic:"Обучение",description:"Знакомство с плеером",
              main_point:"Нажмите на время, чтобы перейти к фрагменту.",
              summary:[{start:0,heading:"Показ",text:"Демонстрация"}],
              transcript:[{start:23,text:"<img src=x> Это текст."}]}});
        }
        if (a.action === "event") events.push(a);
        if (privatePlay) return json({ state, owner: true, embed_id: "example" });
        if (a.action === "heart") liked = a.liked;
        return json({
          state,
          liked,
          hearts: 18 + Number(liked),
          session: "test",
          embed_id: "example",
        });
      }
      return route.abort();
    });
    async function shot(name, width) {
      await p.evaluate(() => document.fonts.ready);
      assert(
        await p.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
        name + width,
      );
      if (output)
        await p.screenshot({
          path: path.join(output, name + width + ".png"),
          fullPage: true,
        });
    }
    for (const width of [320, 390, 1440]) {
      publicView = width !== 390;
      await p.setViewportSize({ width, height: width === 1440 ? 960 : 844 });
      await p.goto(owner + "/admin/");
      const view = p.getByRole("button", { name: "Открыть без учёта в статистике" }).first();
      await view.waitFor();
      await shot("publications", width);
      if (width <= 760) {
        const name = await p.locator(".row .row-title").first().boundingBox();
        const actions = await p.locator(".row .actions").first().boundingBox();
        assert(name.width > width * 0.53 && actions.y >= name.y + name.height);
      }
      await p.locator('[data-command="publish"]').click();
      await p.getByLabel("Название", {exact:true}).fill("Тест");
      await p.locator('#modal input[type="file"]').first().setInputFiles({
        name: "test.txt", mimeType: "text/plain", buffer: Buffer.from("sample")
      });
      await shot("new-publication", width);
      await p.getByRole("button", {name:"Отмена"}).click();
      const tab = p.context().waitForEvent("page", { timeout: 3000 });
      await view.click();
      const opened = await tab;
      await opened.getByText("Материал").waitFor({ timeout: 3000 });
      assert.equal(opened.url(), owner + (publicView ? "/s/demo/" : "/admin/view/private/"));
      await opened.close();
      await p.getByRole("button", { name: "Видео", exact: true }).click();
      await p.getByText(fixture.title).first().waitFor();
      await shot("videos", width);
      await p.locator('.video-top [data-command="tiles"]').click();
      await p.waitForFunction(() => document.querySelector(".video-tiles .poster img")?.naturalWidth === 1200);
      await shot("video-tiles", width);
      await p.locator('.video-top [data-command="list"]').click();
      await p.locator('.video-card').first().waitFor();
      assert.equal(await p.locator(".poster").count(), 0);
      for (const name of ["Смотреть", "Смотреть без учёта в статистике"]) {
        const watch = p.getByRole("button", { name, exact: true }).first();
        if (publicView) {
          state = "ready";
          privatePlay = true;
          events.length = 0;
          const popup = p.context().waitForEvent("page", { timeout: 3000 });
          await watch.click();
          const video = await popup;
          await video.frameLocator("iframe").getByText("Демо плеера").waitFor({ timeout: 3000 });
          assert.equal(video.url(), fixture.links[0].url);
          assert(await video.locator("#heart").isHidden());
          await video.getByText("Ваш просмотр не учитывается в статистике Share.").waitFor();
          await video.close();
          assert.deepEqual(events, []);
          privatePlay = false;
          continue;
        }
        await watch.click();
        await p.frameLocator("iframe").getByText("Демо плеера").waitFor();
        await shot("private-player", width);
        await p.locator("#modal").getByRole("button", { name: "Закрыть" }).click();
        await p.locator("iframe").waitFor({ state: "detached" });
      }
      for (const keep of [true, false]) {
        await p.getByRole("button", { name: "Удалить", exact: true }).first().click();
        const option = p.getByLabel("Оставить видео в Kinescope");
        assert.equal(await option.isChecked(), false);
        if (keep) await option.check();
        await p.getByText("Продолжить", { exact: true }).click();
        await p.getByText(keep ? "Удалить из Share" : "Удалить навсегда", { exact: true }).click();
        await p.locator("#modal").waitFor({ state: "hidden" });
        assert.deepEqual(removals.pop(), {
          action: "delete", video_id: fixture.video_id, confirm: true, keep_kinescope: keep,
        });
      }
      if (width === 320) {
        await p.getByText("Загрузить видео", { exact: true }).click();
        await p.locator("#video-file").setInputFiles({
          name: "test.mp4",
          mimeType: "video/mp4",
          buffer: Buffer.from("0000ftypisom"),
        });
        await p.getByText("Загрузить", { exact: true }).click();
        await p.getByText("Повторить", { exact: true }).click();
        await p.getByText("Передача завершена").waitFor();
        assert.deepEqual([beginnings, finished, offset], [1, 1, 12]);
        await p.locator(".toast").waitFor({ state: "detached", timeout: 5000 });
      }
      await p
        .getByRole("button", { name: "Аналитика", exact: true })
        .first()
        .click();
      await p.getByText("Досмотры", { exact: true }).first().waitFor();
      await p.getByText("Kinescope · весь ролик").waitFor();
      await p.getByText("Глубина просмотра").waitFor();
      await shot("analytics", width);
      state = "waiting";
      liked = false;
      events.length = 0;
      await p.goto(owner + "/v/sample");
      await p.locator("#waiting").waitFor();
      await shot("waiting", width);
      assert.equal(events.length, 0);
      state = "ready";
      await p.locator("iframe").waitFor({ timeout: 8000 });
      await p.frameLocator("iframe").getByText("Демо плеера").waitFor();
      await p.locator("#heart").click();
      await p.locator('#heart[aria-pressed="true"]').waitFor();
      await shot("player", width);
      const badge = p.locator("#selfshare-about");
      assert.equal(await badge.locator("a").getAttribute("href"), "/about/");
      assert((await badge.boundingBox()).y + 36 <= (await p.locator("#stage").boundingBox()).y);
      await badge.locator("input").click();
      assert(await badge.isHidden());
      await p.locator("#heart").click();
      await p.locator('#heart[aria-pressed="false"]').waitFor();
      assert.equal(await p.locator("#heart span").textContent(), "18");
      await p.waitForTimeout(1200);
      assert(events.some((e) => e.playing && e.position === 1));
      annotated = true;
      await p.evaluate(()=>document.dispatchEvent(new Event("visibilitychange")));
      await p.locator("#notes").waitFor();
      const stageBox = await p.locator("#stage").boundingBox(), side = await p.locator("#notes").boundingBox();
      assert(width > 940 ? side.x > stageBox.x + stageBox.width : side.y > stageBox.y + stageBox.height);
      await p.getByText("Расшифровка", {exact:true}).click();
      assert.equal(await p.locator("#transcript img").count(),0);
      await p.locator("#transcript button").click();
      await p.frameLocator("iframe").locator('body[data-seek="23"]').waitFor();
      await shot("notes",width);
      annotated = false;
      state = "closed";
      await p.evaluate(() =>
        document.dispatchEvent(new Event("visibilitychange")),
      );
      await p.locator("iframe").waitFor({ state: "detached" });
      assert.equal(await p.locator("#transcript").textContent(),"");
    }
    state = "expired";
    await p.goto(owner + "/v/sample");
    await p.locator("form input").fill("Тест");
    await p.getByText("Запросить доступ").click();
    await p.getByText("Запрос отправлен владельцу.").waitFor();
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})();
