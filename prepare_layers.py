"""Build a local, offline point index from the public Traditional Chinese map.

This optional maintainer tool is never imported or run by the desktop app.
Only category names, stable IDs, numerical locations and small monster
thumbnails enter the index. No browser profiles or collection state.
"""
from __future__ import annotations

import json
from pathlib import Path

SITE = "https://azurpromiliawiki.net/zh-tw/map/"
BOSS_MAP = "https://promiliadex.com/zh-tw/map/sprout-valley/"
FILE = Path(__file__).resolve().parent / "assets" / "local-layers.json"

# Use an isolated browser context to read the map as presented to visitors.
# No private APIs, saved cookies, or player state are involved.
EXTRACT = r"""async () => {
  const kinds = Object.fromEntries(Object.entries(MAPD.types)
    .filter(([k,t]) => t.c !== "egg")
    .map(([k,t]) => [k,[t.c,t.zht || t.zh]]));
  const monsters = new Map(has("kibo").map(p => [String(p.id),p]));
  const cells = new Map();
  const zones = {}, anchors = {}, traits = {};
  for(const [src,dst] of [["xysg","west"],["fls","east"]]) {
    const rows = [], ref = [];
    for(const [type,x,y,id,name,kibo] of MAPD.maps[src]) {
      if(MAPD.types[type].c === "egg") ref.push([x,y]);
      else if(MAPD.types[type].c === "boss" && name) {
        // Keep the original marker ID so existing visits remain valid.
        const code = "boss_"+id;
        kinds[code] = ["boss", name];
        const baseName = name.replace(/^幻域獸·/,"");
        const matches = [...monsters.values()].filter(k => k.n === baseName);
        const actor = monsters.get(String(kibo)) || (matches.length===1 ? matches[0] : null);
        if(actor && actor.n === baseName) cells.set(code,actor.i);
        rows.push([code,x,y,String(id)]);
      }
      else rows.push([String(type),x,y,String(id)]);
    }
    for(const [key,points] of Object.entries(SPAWNS[src])) {
      const code = "kb_"+key;
      const actor = monsters.get(String(key));
      kinds[code] = ["kibo",actor.n];
      traits[code] = [actor.el,actor.work];
      cells.set(code,actor.i);
      for(const [x,y] of points) rows.push([code,x,y,code+"_"+x+"_"+y]);
    }
    zones[dst] = rows;
    anchors[dst] = ref;
  }
  // Use the same tile and ID mapping as the public selector. Check every
  // displayed thumbnail before trusting the offsets for both regions.
  const buttons = [...document.querySelectorAll("#mside [data-kpick]")];
  const style = getComputedStyle(buttons[0].querySelector(".spr"));
  const size = parseFloat(style.width);
  const [cols,rows] = style.backgroundSize.split(" ").map(v=>parseFloat(v)/size);
  const sheet = new Image();
  sheet.src = style.backgroundImage.split('"')[1];
  if(new URL(sheet.src).origin !== location.origin) throw Error("Unexpected image host");
  await sheet.decode();
  const step = sheet.naturalWidth/cols;
  if(!Number.isInteger(step) || step<32 || sheet.naturalHeight!==rows*step)
    throw Error("Unknown portrait grid");
  for (const btn of buttons) {
    const el = getComputedStyle(btn.querySelector(".spr"));
    const [u,v] = el.backgroundPosition.split(" ").map(t=>-parseFloat(t)/size);
    if(monsters.get(btn.dataset.kpick)?.i !== v*cols+u || el.backgroundImage!==style.backgroundImage)
      throw Error("Unknown portrait order");
  }
  const thumb = document.createElement("canvas");
  thumb.width = thumb.height = 64;
  const painter = thumb.getContext("2d",{willReadFrequently:true});
  painter.imageSmoothingQuality = "high";
  const portraits = {};
  for (const [code,slot] of cells) {
    if(!Number.isInteger(slot) || slot<0 || slot>=cols*rows) throw Error("Invalid portrait");
    painter.clearRect(0,0,64,64);
    painter.drawImage(sheet,(slot%cols)*step,Math.floor(slot/cols)*step,step,step,0,0,64,64);
    const image = painter.getImageData(0,0,64,64).data;
    if(image.filter((v,i)=>i%4===3 && v>25).length<100) throw Error("Empty portrait");
    portraits[code] = thumb.toDataURL("image/png").split(",")[1];
  }
  return {index:{format:1,kinds,zones,portraits,traits},anchors};
}"""


# These two bosses have distinct named map illustrations in the western
# region, but no matching ID in the main selector. Never guess by position.
BOSS_ICONS = r"""async names => {
   const out = {};
   for(const name of names) {
     const nodes = [...document.images].filter(el=>el.alt===name);
     const el = nodes.find(e=>e.classList.contains("ent-chip-ic")) || nodes.find(e=>e.classList.contains("map-dir-ic-boss"));
     if(!el || new URL(el.src).origin!==location.origin) continue;
     el.loading="eager";
     await Promise.race([el.decode(),new Promise((_,reject)=>setTimeout(()=>reject(Error('Thumbnail unavailable')),10000))]);
     const c = document.createElement("canvas"); c.width=c.height=64;
     const p = c.getContext('2d'); p.imageSmoothingQuality="high";
     p.drawImage(el,0,0,64,64);
     out[name] = c.toDataURL("image/png").split(",")[1];
   }
   return out;
}"""


def supplement_bosses(browser,index):
    missing={name:code for code,(kind,name) in index["kinds"].items()
             if kind=="boss" and code not in index["portraits"]
             and name in ("黃羽阿爾比","巨刺兇鳥")}
    if not missing:
        return
    page=browser.new_page()
    try:
        response=page.goto(BOSS_MAP,wait_until="commit",timeout=15000)
        if not response or not response.ok or page.url!=BOSS_MAP:
            raise ValueError("無法確認首領圖示來源")
        for name in missing:
            page.wait_for_selector(f'img[alt="{name}"]',state="attached",timeout=16000)
        photos=page.evaluate(BOSS_ICONS,list(missing))
        for name,code in missing.items():
            if name in photos:
                index["portraits"][code]=photos[name]
    finally:
        page.close()


def element_icons(browser):
    """Read the element badges from the public index, using the site's offsets."""
    page=browser.new_page()
    try:
        page.goto("https://azurpromiliawiki.net/zh-tw/kibo/",wait_until="domcontentloaded")
        page.wait_for_selector('button[data-kf="el"] .spr')
        return page.evaluate(r"""async () => {
          const icons = {}, images = new Map();
          for (const item of document.querySelectorAll('button[data-kf="el"] .spr')) {
            const key = item.closest('button').dataset.v;
            const st = getComputedStyle(item);
            const url = st.backgroundImage.split('"')[1];
            if (new URL(url).origin !== location.origin) throw Error("Unknown icon host");
            if (!images.has(url)) {
              const img = new Image(); img.src = url;
              await img.decode();
              images.set(url,img);
            }
            const img = images.get(url);
            const ratio = img.naturalWidth/parseFloat(st.backgroundSize);
            const [x,y] = st.backgroundPosition.split(" ").map(v=>-parseFloat(v)*ratio);
            const size = parseFloat(st.width)*ratio;
            const c = document.createElement("canvas"); c.width=c.height=64;
            c.getContext("2d").drawImage(img,x,y,size,size,0,0,64,64);
            icons[key] = c.toDataURL("image/png").split(",")[1];
          }
          return icons;
        }""")
    finally:
        page.close()


def extract():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        try:
            page = browser.new_page()
            response = page.goto(SITE, wait_until="domcontentloaded")
            if not response or not response.ok or page.url != SITE:
                raise ValueError("無法開啟指定的公開地圖")
            page.wait_for_selector("#mside [data-kpick]", timeout=30000)
            data=page.evaluate(EXTRACT)
            data["index"]["elements"]=element_icons(browser)
            supplement_bosses(browser,data["index"])
            return data
        finally:
            browser.close()


def build():
    from atlas import REGIONS
    from layers import Catalog, world_xy
    import plan_patrol
    data = extract()
    index = data["index"]
    catalog = Catalog(index)
    if not set(catalog.groups["kibo"])<=catalog.portraits.keys() & catalog.traits.keys():
        raise ValueError("奇波圖片或分類對應不完整，保留原索引")
    print(len(catalog.portraits), "monster thumbnails")
    for zone, region in REGIONS.items():
        # A shifted coordinate origin should not silently produce a bad map.
        refs = [world_xy(*pt) for pt in data["anchors"][zone]]
        matches = set()
        for point in region.base:
            closest = min(refs, key=lambda p: region.metres(p, point.xy))
            if region.metres(closest, point.xy) < 12:
                matches.add(closest)
        if len(matches) < .9 * len(region.base):
            raise ValueError("Wiki 與本機地圖的座標對不上")
        print(region.name, len(catalog.by_key[zone]), "points,", len(matches), "aligned egg anchors")
    plan_patrol.build(catalog)
    temp = FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(index, ensure_ascii=False, separators=(",",":")), "utf8")
    temp.replace(FILE)


if __name__ == "__main__":
    build()
