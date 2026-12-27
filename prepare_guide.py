"""Optional build tool for a private, offline Traditional Chinese guide.

Uses only the two public wiki pages as shown in a clean browser. The packaged
application does not import this module or send frames to the wiki.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path

from guide_data import FILE, SITE, Guide, GROUPS, QUALITIES, VARIANTS, skill_text


def lettering(pets, factors, font_path):
    """Precompute small reference glyphs. No OCR download or font needed at play time."""
    from PIL import ImageFont
    import cv2
    import numpy as np

    def glyphs(chars, size, weight, d):
        f=ImageFont.truetype(str(font_path),size)
        f.set_variation_by_axes([weight])
        def letter(c):
            glyph,(x,y)=f.getmask2(c,mode="L")
            w,h=glyph.size
            x+=round((size-f.getlength(c))*.5)
            y-=round(size*.11)
            raw=np.zeros((size*3,size*3),np.uint8)
            raw[y+size:y+size+h,x+size:x+size+w]=np.asarray(glyph,dtype=np.uint8).reshape(h,w)
            return cv2.resize(raw[size:2*size,size:2*size],(d,d),interpolation=cv2.INTER_AREA)
        return np.array([letter(c) for c in chars])

    def pack(samples):
        return base64.b64encode(samples.tobytes()).decode("ascii")

    words = [row["n"] for row in pets+factors]+list(VARIANTS)+list(QUALITIES)
    chars = "".join(sorted(set("".join(words))))
    return dict(chars=chars, letters=pack(glyphs(chars,54,400,20)),
                title=pack(np.hstack(glyphs("奇波餵食",50,700,25))),
                potential=pack(np.hstack(glyphs("潛能",50,650,22))))


# The page renders the initial view on the server. Interacting with a filter or
# stage loads the complete public tables and the same sprite used by the list.
FACES = r"""async () => {
 const src=SP.kibo, img=new Image();
 img.src="/img/sprite_kibo.webp"+(src.v?"?v="+encodeURIComponent(src.v):"");
 await img.decode();
 const c=document.createElement("canvas"), d=src.cell, ctx=c.getContext("2d");
 c.width=c.height=d;
 const out={};
 for (const k of DB.zht.kibo) {
   const id=k.id, i=src.idx[id];
   if(i==null) continue;
   ctx.clearRect(0,0,d,d);
   ctx.drawImage(img,i%src.cols*d,Math.floor(i/src.cols)*d,d,d,0,0,d,d);
   out[id]=c.toDataURL("image/png").split(",")[1];
 }
 return out;
}"""


def fetch():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as api:
        browser=api.chromium.launch(channel="msedge",headless=True)
        try:
            page=browser.new_page(locale="zh-TW")
            def visit(route,label,table):
                url=SITE+route
                response=page.goto(url,wait_until="domcontentloaded")
                if not response or not response.ok or page.url!=url:
                    raise ValueError("無法開啟公開圖鑑")
                page.wait_for_function("() => typeof DB!=='undefined' && DB.zht && DB.zht.kibo && SP.kibo")
                page.locator("button").filter(has_text=label).first.click()
                page.wait_for_function("key => DB.zht[key]",arg=table)
                return page.evaluate("key => DB.zht[key]",table)
            factors=visit("factors/","彩色因子","factors")
            souls=visit("k/500602/","階段 Ⅱ","kibosoul")
            return dict(format=1, factors=factors, souls=souls, kibo=page.evaluate("DB.zht.kibo"),
                        faces=page.evaluate(FACES))
        finally:
            browser.close()


def build():
    data=fetch()
    font=Path(os.environ.get("GUIDE_FONT", str(Path(os.environ["WINDIR"])/"Fonts/NotoSansTC-VF.ttf")))
    data["glyphs"]=lettering(data["kibo"],data["factors"],font)
    guide=Guide(data)
    if (len(guide.pets)<200 or len(guide.factors)<100 or "500602" not in guide.pets
            or {x["g"] for x in guide.factors.values()}!=set(GROUPS)):
        raise ValueError("圖鑑資料不完整，保留舊檔")
    for pet in guide.pets.values():
        if not guide.face(pet["id"]).startswith(b"\x89PNG"):
            raise ValueError("缺少頭像")
        if pet.get("soul") and len(guide.souls[pet["soul"][0]]["st"])!=5:
            raise ValueError("缺少源脈資料")
        for skill in pet["skills"]:
            for level in range(1,6):
                skill_text(skill,level)
    output=json.dumps(data,ensure_ascii=False,separators=(",",":"))
    if len(output.encode("utf-8"))>24*1024*1024:
        raise ValueError("資料超出大小限制")
    tmp=FILE.with_suffix(".tmp")
    tmp.write_text(output,"utf-8")
    tmp.replace(FILE)
    print(f"已建立 {len(guide.pets)} 筆奇波與 {len(guide.factors)} 種因子")


if __name__=="__main__":
    build()
