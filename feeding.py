"""Recognize the Traditional Chinese feeding screen using a small closed vocabulary."""
from __future__ import annotations

import base64
import logging

import cv2
import numpy as np

from guide_data import Feeding, Slot, QUALITIES, VARIANTS, guide


def _unit(images):
    x = images.reshape(len(images), -1).astype(np.float32)
    x -= x.mean(axis=1, keepdims=True)
    return x / np.maximum(1., np.linalg.norm(x, axis=1, keepdims=True))


def _blur(img):
    return cv2.GaussianBlur(img,(3,3),.68)


def _patch(frame, x, y, w, h, scale, down=1):
    """Sample a UI rectangle in reference pixels. Never retain the capture buffer."""
    a, b = round(x), round(y)
    c, d = round(x + w*scale), round(y + h*scale)
    if a<0 or b<0 or c>frame.shape[1] or d>frame.shape[0] or c<=a or d<=b:
        return None
    return cv2.resize(frame[b:d,a:c,:3], (w//down,h//down),
                      interpolation=cv2.INTER_AREA if scale*down>=1 else cv2.INTER_LINEAR)


def _anchor(area, target):
    if area is not None:
        gray=cv2.cvtColor(area,cv2.COLOR_BGR2GRAY)
        score=cv2.matchTemplate(_blur(gray),target,cv2.TM_CCOEFF_NORMED)
        _,high,_,(x,y)=cv2.minMaxLoc(score)
        if high >= .53:
            return x*2, y*2
    return None


class FeedingReader:
    """Detect two independent labels before doing any name or factor matching."""
    def __init__(self, data):
        self.data=data
        masks=data.glyphs
        def unpack(key, shape):
            return np.frombuffer(base64.b64decode(masks[key],validate=True),np.uint8).reshape(shape)
        self.title=_blur(unpack("title",(25,100)))
        self.potential=_blur(unpack("potential",(22,44)))
        chars=masks["chars"]
        letters=unpack("letters",(len(chars),20,20))
        self.templates=_unit(np.stack([_blur(x) for x in letters]))
        def words(names):
            return [(n,np.array([chars.index(c) for c in n])) for n in names]
        self.variants=words(VARIANTS)
        self.names=words(data.by_name)
        # A quality suffix narrows the vocabulary. At small resolutions even a
        # stroke of the adjacent icon can resemble a character of an unrelated word.
        self.reversed_factors={}
        self.alphabet={}
        for graded in (False,True):
            candidates=words(f["n"][::-1] for f in data.factors.values() if (len(f["fx"])==3)==graded)
            self.reversed_factors[graded]=candidates
            self.alphabet[graded]=np.zeros(len(chars),bool)
            for _,ids in candidates:
                self.alphabet[graded][ids]=True
        self.grades=words(QUALITIES)
        self.max_name=min(10,max(len(n) for n in data.by_name)+2)
        self.pet_ids=np.unique(np.concatenate([v for _,v in self.names+self.variants]))
        factor_chars=self.alphabet[True]|self.alphabet[False]
        for _,ids in self.grades:
            factor_chars[ids]=True
        self.factor_ids=np.flatnonzero(factor_chars)

    def locate(self,frame):
        h,w=frame.shape[:2]
        if h<420 or w<670:
            return None
        # Width/height vary in windowed mode. Use the title on the left and
        # the potential button on the right to anchor the two parts separately.
        s=min(w/3840, h/2160)
        scales=[s]
        if abs(w/3840 - h/2160)>.008*s:
            scales.append(max(w/3840,h/2160))
            # Client screenshots sometimes omit the last few rows/columns.
            for v in (1.,2/3,.5,1/3):
                if .95*v<=w/3840<=v and .92*v<=h/2160<=v and v not in scales:
                    scales.insert(0,v)
        for scale in scales:
            dx=max(0,(w-3840*scale)/2)
            dy=max(0,(h-2160*scale)/2)
            for left,top in ([(0,0),(dx,dy)] if max(dx,dy)>3 else [(0,0)]):
                header=_patch(frame,left+90*scale,top,420,180,scale,2)
                if _anchor(header,self.title) is None:
                    continue
                right=w-left
                center=h/2
                area=_patch(frame,right-551*scale,center+120*scale,480,252,scale,2)
                hit=_anchor(area,self.potential)
                if hit is None:
                    continue
                # Relative to the right edge and vertical centre in a 3840x2160 UI.
                ox,oy=hit[0]-190,hit[1]-90
                return scale, right+(ox if abs(ox)>4 else 0)*scale, center+(oy if abs(oy)>4 else 0)*scale
        return None

    def _letters(self,ink,centres,pitch,ids):
        # Normalize each cell, allow a 2-pixel shift in the 20x20 reference.
        boxes=[]
        radius=.6*pitch
        for x,y in centres:
            tile=ink[round(y-radius):round(y+radius),round(x-radius):round(x+radius)]
            boxes.append(_blur(cv2.resize(tile,(24,24),interpolation=cv2.INTER_AREA)))
        shifted=np.lib.stride_tricks.sliding_window_view(np.stack(boxes),(20,20),axis=(1,2))
        patch=_unit(shifted.reshape(-1,20,20))
        scores=np.einsum("ik,jk->ij",patch,self.templates[ids],optimize=False)
        out=np.zeros((len(centres),len(self.templates)),np.float32)
        out[:,ids]=scores.reshape(len(centres),25,-1).max(axis=1)
        return out

    @staticmethod
    def _match(scores, words, threshold=.64):
        # Reject incomplete labels and close calls; never infer a pet from its factors.
        best,second,found=0.,0.,""
        maxima=scores.max(axis=1)
        for word,indices in words:
            n=len(word)
            if n>len(scores) or (n<len(scores) and maxima[n]>.64):
                continue
            sims=scores[np.arange(n),indices]
            if sims.min()<.46 or (maxima[:n]-sims).max()>.14:
                continue
            score=float(sims.mean())
            if score>best:
                best,second,found=score,best,word
            elif score>second:
                second=score
        return found if best>=threshold and best-second>=.035 else ""

    def pet(self,image):
        ink=np.clip((183-image.max(2).astype(np.float32))*3,0,255).astype(np.uint8)
        cells=[(61+54.4*i,54) for i in range(self.max_name)]
        scores=self._letters(ink,cells,54.4,self.pet_ids)
        variant=self._match(scores[:2],self.variants,.69)
        return self._match(scores[len(variant):],self.names),variant

    def slot(self,image,position):
        # Text is right-aligned. White outlined labels, gold labels, and
        # dark lettering on rainbow backgrounds need different ink masks.
        bg=image[9:63,324:331].mean(axis=(0,1))
        if bg.min()>197:
            ink=205.-image.max(2).astype(np.float32)
        elif bg.max()<155 and bg[2]>bg[0]+5:
            ink=image[:,:,1].astype(np.float32)-126.
        else:
            ink=image.min(2).astype(np.float32)-166.
        mask=np.clip(ink*2.7,0,255).astype(np.uint8)
        if mask[15:57,252:320].std()<14:
            return None
        centres=[(300.5-38.7*i,36) for i in range(4)]
        centres.extend((204.-38.7*i,36) for i in range(4))
        scores=self._letters(mask,centres,38.7,self.factor_ids)
        grade=self._match(scores[:2][::-1],self.grades,.61)
        # Single-effect factors do not have a suffix, including gold innate ones.
        offset=4 if grade else 0
        graded=bool(grade)
        letters=scores[offset:offset+4]
        letters[:,~self.alphabet[graded]]=0
        word=self._match(letters,self.reversed_factors[graded],.62)
        if not word:
            return None
        name=word[::-1]
        f=self.data.factors[name]
        return Slot(position, name, grade or ("卓越" if f.get("top") else ""))

    def read(self,frame):
        hit=self.locate(frame)
        if hit is None:
            return None
        scale,right,center=hit
        namebox=_patch(frame,right-1040*scale,center-720*scale,666,112,scale)
        slots=_patch(frame,right-1097*scale,center+319*scale,896,322,scale)
        if namebox is None or slots is None:
            return None
        name,variant=self.pet(namebox)
        found=[]
        for row in range(4):
            y=round(82.8*row)
            for col,x in enumerate((0,561)):
                item=self.slot(slots[y:y+72,x:x+334],2*row+col)
                if item:
                    found.append(item)
        h,w=frame.shape[:2]
        return Feeding(name,variant,tuple(found),(scale/h,right/w,center/h))


def create_reader():
    data=guide()
    if data and data.glyphs:
        try:
            return FeedingReader(data)
        except (ValueError,KeyError,TypeError,IndexError,cv2.error):
            logging.getLogger("eggmap").warning("餵食畫面字形資料不完整，略過圖鑑辨識")
    return None
