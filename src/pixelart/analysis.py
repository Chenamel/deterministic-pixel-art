"""Bounded textual facts about pixels, with no aesthetic pass/fail."""
from array import array
from collections import Counter
import hashlib
import string
import sys

from PIL import Image, ImageChops

from .core import PixelArtError, dimensions
from .context import _box, _context
from .metadata import merge_layout, rgba_digest

SYMBOLS = string.digits + string.ascii_uppercase + string.ascii_lowercase
_ALPHA_SHIFT = 24 if sys.byteorder == 'little' else 0
_NZ_LUT = [0] + [255] * 255
_ONE_LUT = [0] + [1] * 255
_PARTIAL_LUT = [0] + [255] * 254 + [0]


def _rgba(value):
    return list(value.to_bytes(4, 'big'))


def _rect(bounds, origin):
    x0,y0,x1,y1=bounds
    return [x0+origin[0],y0+origin[1],x1-x0,y1-y0]


def _components(mask,w,h,neighbors,origin):
    count=mask.count(1)
    if not count:
        return dict(count=0,largest=[],omitted=0)
    if count==w*h:
        return dict(count=1,largest=[dict(pixels=count,bbox=[*origin,w,h])],omitted=0)
    diag=1 if neighbors==8 else 0
    parent=[];pixels=[];x0s=[];y0s=[];x1s=[];y1s=[]
    def find(i):
        while parent[i]!=i:
            parent[i]=parent[parent[i]]
            i=parent[i]
        return i
    prev_runs=[]
    for y in range(h):
        row=mask[y*w:(y+1)*w]
        curr_runs=[]
        pos=row.find(1)
        while pos!=-1:
            end=row.find(0,pos+1)
            if end==-1:end=w
            rid=len(parent)
            parent.append(rid);pixels.append(end-pos)
            x0s.append(pos);y0s.append(y);x1s.append(end);y1s.append(y+1)
            curr_runs.append((pos,end,rid))
            pos=row.find(1,end+1) if end<w else -1
        if prev_runs and curr_runs:
            pi=0;pn=len(prev_runs)
            for cs,ce,crid in curr_runs:
                c_lo=cs-diag;c_hi=ce+diag
                while pi<pn and prev_runs[pi][1]<=c_lo:
                    pi+=1
                j=pi
                while j<pn and prev_runs[j][0]<c_hi:
                    ra=find(prev_runs[j][2]);rb=find(crid)
                    if ra!=rb:
                        if pixels[ra]<pixels[rb]:ra,rb=rb,ra
                        parent[rb]=ra;pixels[ra]+=pixels[rb]
                        if x0s[rb]<x0s[ra]:x0s[ra]=x0s[rb]
                        if y0s[rb]<y0s[ra]:y0s[ra]=y0s[rb]
                        if x1s[rb]>x1s[ra]:x1s[ra]=x1s[rb]
                        if y1s[rb]>y1s[ra]:y1s[ra]=y1s[rb]
                    j+=1
        prev_runs=curr_runs
    ox,oy=origin
    total=0;largest=[]
    for i,p in enumerate(parent):
        if p==i:
            total+=1
            largest.append(dict(pixels=pixels[i],bbox=[x0s[i]+ox,y0s[i]+oy,x1s[i]-x0s[i],y1s[i]-y0s[i]]))
    largest.sort(key=lambda c:(-c['pixels'],c['bbox']))
    if len(largest)>16:largest=largest[:16]
    return dict(count=total,largest=largest,omitted=max(0,total-16))


def _symmetry_images(fg_mask_255,visual_img,w,h):
    result={}
    for axis in ('x','y'):
        if axis=='x':
            half=w//2;pairs=half*h
            if pairs:
                lm=fg_mask_255.crop((0,0,half,h))
                rm=fg_mask_255.crop((w-half,0,w,h)).transpose(Image.Transpose.FLIP_LEFT_RIGHT)
                shape=ImageChops.difference(lm,rm).histogram()[255]
                lv=visual_img.crop((0,0,half,h))
                rv=visual_img.crop((w-half,0,w,h)).transpose(Image.Transpose.FLIP_LEFT_RIGHT)
                dr,dg,db,da=ImageChops.difference(lv,rv).split()
                colors=sum(ImageChops.lighter(ImageChops.lighter(dr,dg),ImageChops.lighter(db,da)).histogram()[1:])
            else:
                shape=colors=0
        else:
            half=h//2;pairs=half*w
            if pairs:
                tm=fg_mask_255.crop((0,0,w,half))
                bm=fg_mask_255.crop((0,h-half,w,h)).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
                shape=ImageChops.difference(tm,bm).histogram()[255]
                tv=visual_img.crop((0,0,w,half))
                bv=visual_img.crop((0,h-half,w,h)).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
                dr,dg,db,da=ImageChops.difference(tv,bv).split()
                colors=sum(ImageChops.lighter(ImageChops.lighter(dr,dg),ImageChops.lighter(db,da)).histogram()[1:])
            else:
                shape=colors=0
        result[axis]=dict(compared_pairs=pairs,silhouette_mismatched_pairs=shape,
                          color_mismatched_pairs=colors,
                          silhouette_mismatch_ratio=shape/pairs if pairs else 0,
                          color_mismatch_ratio=colors/pairs if pairs else 0)
    return result


def _facts(image,origin,excluded):
    rgba=image if image.mode=='RGBA' else image.convert('RGBA');w,h=rgba.size
    raw=rgba.tobytes();values=memoryview(raw).cast('I')
    byteorder=sys.byteorder
    exclude={int.from_bytes(bytes(c),byteorder=byteorder) for c in excluded}
    alpha_ch=rgba.getchannel('A')
    a_hist=alpha_ch.histogram()
    partial_count=sum(a_hist[1:255])
    partial=[]
    if partial_count:
        p_mask=alpha_ch.point(_PARTIAL_LUT)
        pb=p_mask.getbbox()
        if pb is not None:
            px0,py0,px1,py1=pb;pw=px1-px0;p_bytes=p_mask.crop(pb).tobytes();ox,oy=origin
            for ry in range(py1-py0):
                row=p_bytes[ry*pw:(ry+1)*pw]
                pos=row.find(255)
                while pos!=-1:
                    partial.append([px0+pos+ox,py0+ry+oy])
                    if len(partial)>=64:break
                    pos=row.find(255,pos+1)
                if len(partial)>=64:break
    counts=Counter(values)
    hist={};visible=0;has_excluded_hit=False
    for val,cnt in counts.items():
        if (val>>_ALPHA_SHIFT)&0xFF:
            if val in exclude:has_excluded_hit=True
            else:
                visible+=cnt
                hist[int.from_bytes(val.to_bytes(4,byteorder),'big')]=cnt
    if not has_excluded_hit:
        fg_mask_255=alpha_ch.point(_NZ_LUT)
        fg_mask_01=alpha_ch.point(_ONE_LUT)
        visual_img=Image.new('RGBA',(w,h),(0,0,0,0))
        visual_img.paste(rgba,(0,0),fg_mask_255)
        visual_bytes=visual_img.tobytes()
        mask_bytes=fg_mask_01.tobytes()
    else:
        mask_arr=bytearray(w*h)
        vis_arr=array('I');vis_arr.frombytes(raw)
        for i,val in enumerate(values):
            if ((val>>_ALPHA_SHIFT)&0xFF) and val not in exclude:mask_arr[i]=1
            else:vis_arr[i]=0
        mask_bytes=bytes(mask_arr)
        fg_mask_01=Image.frombytes('L',(w,h),mask_bytes)
        fg_mask_255=fg_mask_01.point(_NZ_LUT)
        visual_bytes=vis_arr.tobytes()
        visual_img=Image.frombytes('RGBA',(w,h),visual_bytes)
    top=sorted(hist.items(),key=lambda item:(-item[1],item[0]))[:32]
    if visible:
        x0,y0,x1,y1=fg_mask_255.getbbox()
        box=_rect((x0,y0,x1,y1),origin)
        margins=dict(left=x0,right=w-x1,top=y0,bottom=h-y1)
        sum_y=0
        for y in range(y0,y1):
            sum_y+=mask_bytes[y*w+x0:y*w+x1].count(1)*y
        bh=y1-y0
        t_bytes=fg_mask_01.crop((x0,y0,x1,y1)).transpose(Image.Transpose.TRANSPOSE).tobytes()
        sum_x=0
        for dx in range(x1-x0):
            sum_x+=t_bytes[dx*bh:(dx+1)*bh].count(1)*(x0+dx)
        centroid=[(sum_x+0.5*visible)/visible+origin[0],(sum_y+0.5*visible)/visible+origin[1]]
    else:
        box=None;margins=None;centroid=None
    return dict(rect=[*origin,w,h],visible_pixels=visible,occupancy=visible/(w*h),bbox=box,
        margins=margins,centroid=centroid,
        foreground=dict(rule='alpha>0, excluding exact declared RGBA colors',exclude_colors=[list(c) for c in excluded]),
        colors=dict(count=len(hist),top=[dict(rgba=_rgba(c),pixels=n) for c,n in top],omitted=max(0,len(hist)-32)),
        alpha=dict(histogram=[dict(value=a,pixels=n) for a,n in enumerate(a_hist) if n],
                   partial_pixels=partial_count,partial_coordinates=partial,omitted_coordinates=max(0,partial_count-64)),
        symmetry=_symmetry_images(fg_mask_255,visual_img,w,h),
        components={str(n):_components(mask_bytes,w,h,n,origin) for n in (4,8)},
        rgba_sha256=rgba_digest(rgba),visible_sha256=hashlib.sha256(visual_bytes).hexdigest())


def _grid(image,origin):
    w,h=image.size
    if w>64 or h>64:
        raise PixelArtError(f'grid: selected {w}x{h} at ({origin[0]},{origin[1]}); limit is 64x64. '
                            'Use --region X Y W H in full-image coordinates with W,H<=64 '
                            '(replace --cell if already selected); omit --grid for summary facts')
    raw=image.convert('RGBA').tobytes()
    colors=sorted({raw[i:i+4] for i in range(0,len(raw),4)})
    if len(colors)>62:
        raise PixelArtError(f'grid: selected {w}x{h} at ({origin[0]},{origin[1]}) has {len(colors)} colors; '
                            'limit is 62 exact colors. Use a smaller --region in full-image coordinates '
                            '(replace --cell if selected), or omit --grid; no quantization is applied')
    symbols={c:SYMBOLS[i] for i,c in enumerate(colors)}
    return dict(origin=list(origin),palette={symbols[c]:c.hex().upper() for c in colors},
                rows=[''.join(symbols[raw[(y*w+x)*4:(y*w+x+1)*4]] for x in range(w)) for y in range(h)])


def _comparison(image,other,origin):
    if image.size!=other.size:raise PixelArtError('comparison: dimensions must match the source')
    rgba_a=image if image.mode=='RGBA' else image.convert('RGBA')
    rgba_b=other if other.mode=='RGBA' else other.convert('RGBA')
    w,h=rgba_a.size
    dr,dg,db,da=ImageChops.difference(rgba_a,rgba_b).split()
    raw_changed=sum(ImageChops.lighter(ImageChops.lighter(dr,dg),ImageChops.lighter(db,da)).histogram()[1:])
    vis_a=Image.new('RGBA',(w,h),(0,0,0,0));vis_a.paste(rgba_a,(0,0),rgba_a.getchannel('A').point(_NZ_LUT))
    vis_b=Image.new('RGBA',(w,h),(0,0,0,0));vis_b.paste(rgba_b,(0,0),rgba_b.getchannel('A').point(_NZ_LUT))
    vdr,vdg,vdb,vda=ImageChops.difference(vis_a,vis_b).split()
    vis_diff=ImageChops.lighter(ImageChops.lighter(vdr,vdg),ImageChops.lighter(vdb,vda))
    changed=sum(vis_diff.histogram()[1:])
    bounds=vis_diff.getbbox()
    return dict(changed_visible_pixels=changed,changed_rgba_pixels=raw_changed,
                bbox=_rect(bounds,origin) if bounds else None,
                note='Changed pixels do not establish better artwork.')


def inspect_image(image,context=None,*,region=None,cell=None,grid=False,comparison=None,metadata=None):
    """Return bounded JSON facts. All rectangles are global [x,y,width,height].

    Centroids use visible pixel centers (x+.5,y+.5), not optical-weight estimates.
    Empty foreground has null bbox, margins and centroid. No files are written.
    """
    dimensions(image.size)
    if region is not None and cell is not None:raise PixelArtError('choose region or cell, not both')
    merged,provenance=merge_layout(image,context,metadata)
    ctx=_context(merged,image.size,selected_cell=cell)
    selected=[0,0,*image.size]
    if region is not None:selected=_box(region,image.size,'region')
    if cell is not None:
        found=next((c for c in ctx['cells'] if c['name']==cell),None)
        if found is None:raise PixelArtError(f'cell: unknown name {cell!r}')
        selected=found['rect']
    x,y,w,h=selected;crop=image.crop((x,y,x+w,y+h))
    result=dict(version=1,advisory=True,source_size=list(image.size),mode=image.mode,
        metadata=provenance,facts=_facts(crop,(x,y),ctx['exclude_colors']),cells=[],comparison=None,
        limitations=['Geometry and hashes do not identify objects or judge beauty.',
                     'Foreground uses alpha and explicit exclusions, never inferred background.',
                     'Centroid and symmetry are measurements, not requirements.'])
    if region is None and cell is None:
        for item in ctx['cells']:
            cx,cy,cw,ch=item['rect']
            result['cells'].append(dict(name=item['name'],**_facts(image.crop((cx,cy,cx+cw,cy+ch)),(cx,cy),ctx['exclude_colors'])))
    if grid:result['grid']=_grid(crop,(x,y))
    if comparison is not None:
        if comparison.size!=image.size:raise PixelArtError('comparison: dimensions must match the source')
        result['comparison']=_comparison(crop,comparison.crop((x,y,x+w,y+h)),(x,y))
    return result
