"""Explicit pixel edits and raw RGBA edit-boundary verification."""
from array import array
from copy import deepcopy
from collections.abc import Mapping
import sys
from PIL import Image, ImageChops, ImageDraw
from .core import PixelArtError, color, dimensions
from .context import _box

_NZ_LUT = [0] + [255] * 255


def _check_edit_image(image, where):
    dimensions(image.size)
    if getattr(image, 'n_frames', 1) != 1:
        raise PixelArtError(f'{where}: animated/multiframe images are not supported')
    if image.mode not in ('1', 'L', 'LA', 'P', 'RGB', 'RGBA'):
        raise PixelArtError(
            f'{where}: requires decoded 8-bit grayscale, palette, RGB or RGBA pixels'
        )


def replace_cell(spec,name,replacement):
    """Return a new valid atlas spec; no I/O and no change to the original."""
    from .spec import render
    if not isinstance(spec,dict) or spec.get('kind')!='atlas':
        raise PixelArtError('replace-cell: expected an atlas spec')
    render(spec)
    result=deepcopy(spec)
    matches=[cell for cell in result['cells'] if cell['name']==name]
    if len(matches)!=1:raise PixelArtError(f'replace-cell: unknown cell {name!r}')
    if render(matches[0]['spec']).size!=render(replacement).size:
        raise PixelArtError('replace-cell: replacement dimensions must match the existing cell')
    matches[0]['spec']=deepcopy(replacement)
    render(result)
    return result


def _allowed_mask(size,regions,mask,where):
    """The shared explicit union contract; never infer an object's selection."""
    if regions is not None and not isinstance(regions,(list,tuple)):
        raise PixelArtError(f'{where}.regions: expected a list of rectangles')
    if not regions and mask is None:raise PixelArtError(f'{where}: declare allowed regions or a mask')
    allowed=Image.new('L',size);pen=ImageDraw.Draw(allowed)
    for region in regions or []:
        x,y,w,h=_box(region,size,where+'.region')
        pen.rectangle((x,y,x+w-1,y+h-1),fill=255)
    if mask is not None:
        if getattr(mask, 'n_frames', 1) != 1:
            raise PixelArtError(f'{where}.mask: animated/multiframe masks are not supported')
        if mask.size!=size:raise PixelArtError(f'{where}.mask: dimensions must match')
        if mask.mode in ('RGBA','LA'):channel=mask.getchannel('A')
        elif mask.mode in ('L','1'):channel=mask.convert('L')
        else:raise PixelArtError(f'{where}.mask: use L/1 intensity or RGBA/LA alpha')
        allowed.paste(255,(0,0),channel.point(_NZ_LUT))
    return allowed


def recolor_image(image,mapping,*,regions=None,mask=None):
    """Return fresh RGBA pixels and a report, with no writes or input mutation.

    Mapping is a dict or a nonempty list of (source, target) color pairs. Each
    unique decoded source RGBA is matched against the original pixels, only
    inside the declared region/mask union. No chained replacement or inferred
    object selection takes place. Returned pixels do not inherit PNG metadata;
    callers must validate source layout and publish a fresh output record.
    """
    _check_edit_image(image, 'recolor')
    pairs=list(mapping.items()) if isinstance(mapping,Mapping) else mapping
    if not isinstance(pairs,(list,tuple)) or not pairs:
        raise PixelArtError('recolor.mapping: expected a nonempty mapping or list of color pairs')
    lookup={};records=[]
    byteorder=sys.byteorder
    for index,pair in enumerate(pairs):
        if not isinstance(pair,(list,tuple)) or len(pair)!=2:
            raise PixelArtError(f'recolor.mapping[{index}]: expected source and target colors')
        source=bytes(color(pair[0]));target=bytes(color(pair[1]))
        source_u32=int.from_bytes(source,byteorder);target_u32=int.from_bytes(target,byteorder)
        if source_u32 in lookup:
            raise PixelArtError(f'recolor.mapping[{index}]: duplicate source RGBA {source.hex().upper()}')
        lookup[source_u32]=(target_u32,index)
        records.append(dict(source=source.hex().upper(),target=target.hex().upper(),
                            matched_pixels=0,changed_rgba_pixels=0))
    allowed=_allowed_mask(image.size,regions,mask,'recolor')
    allowed_pixels=allowed.histogram()[255]
    rgba=image if image.mode=='RGBA' else image.convert('RGBA')
    out_arr=array('I')
    out_arr.frombytes(rgba.tobytes())
    changed=0
    matched_counts=[0]*len(records)
    changed_counts=[0]*len(records)
    bbox=allowed.getbbox()
    if bbox is not None:
        w=image.width
        bx0,by0,bx1,by1=bbox
        bw=bx1-bx0
        bh=by1-by0
        lookup_get=lookup.get
        if allowed_pixels==bw*bh:
            for y in range(by0,by1):
                row_start=y*w+bx0
                for idx in range(row_start,row_start+bw):
                    src=out_arr[idx]
                    repl=lookup_get(src)
                    if repl is not None:
                        tgt,rec_idx=repl
                        matched_counts[rec_idx]+=1
                        if src!=tgt:
                            out_arr[idx]=tgt
                            changed_counts[rec_idx]+=1
                            changed+=1
        else:
            permissions=allowed.tobytes()
            for y in range(by0,by1):
                row_start=y*w+bx0
                for idx in range(row_start,row_start+bw):
                    if not permissions[idx]:continue
                    src=out_arr[idx]
                    repl=lookup_get(src)
                    if repl is not None:
                        tgt,rec_idx=repl
                        matched_counts[rec_idx]+=1
                        if src!=tgt:
                            out_arr[idx]=tgt
                            changed_counts[rec_idx]+=1
                            changed+=1
    for record,m_count,c_count in zip(records,matched_counts,changed_counts):
        record['matched_pixels']=m_count
        record['changed_rgba_pixels']=c_count
    candidate=Image.frombytes('RGBA',image.size,out_arr.tobytes())
    report=dict(version=1,operation='recolor',size=list(image.size),
        allowed_pixels=allowed_pixels,mappings=records,
        matched_pixels=sum(matched_counts),
        changed_rgba_pixels=changed,no_op=changed==0,
        unmatched_sources=[record['source'] for record in records if not record['matched_pixels']],
        note='Exact scoped RGBA replacement; no object identification or aesthetic acceptance. '
             'Changed RGBA includes invisible RGB changes under zero alpha.')
    return candidate,report


def verify_edit(image,comparison,*,regions=None,mask=None):
    """Check candidate vs baseline, including RGB hidden under zero alpha.

    Allowed regions and mask combine by union. Masks use alpha (RGBA/LA) or
    nonzero intensity (L/1); RGB masks are rejected to avoid an all-allowed trap.
    All reported rectangles are [x,y,width,height]. No artwork is changed.
    """
    _check_edit_image(image, 'verify.image')
    _check_edit_image(comparison, 'verify.compare')
    if image.size!=comparison.size:raise PixelArtError('verify: comparison dimensions must match')
    allowed=_allowed_mask(image.size,regions,mask,'verify')
    allowed_pixels=allowed.histogram()[255]
    rgba=image if image.mode=='RGBA' else image.convert('RGBA')
    comp=comparison if comparison.mode=='RGBA' else comparison.convert('RGBA')
    dr,dg,db,da=ImageChops.difference(rgba,comp).split()
    any_diff=ImageChops.lighter(ImageChops.lighter(dr,dg),ImageChops.lighter(db,da)).point(_NZ_LUT)
    changed=any_diff.histogram()[255]
    outside_mask=ImageChops.subtract(any_diff,allowed)
    outside=outside_mask.histogram()[255]
    samples=[]
    outside_bbox=None
    if outside:
        bbox=outside_mask.getbbox()
        if bbox is not None:
            bx0,by0,bx1,by1=bbox
            outside_bbox=[bx0,by0,bx1-bx0,by1-by0]
            bw=bx1-bx0
            crop_bytes=outside_mask.crop(bbox).tobytes()
            for ry in range(by1-by0):
                row=crop_bytes[ry*bw:(ry+1)*bw]
                pos=row.find(255)
                while pos!=-1:
                    samples.append([bx0+pos,by0+ry])
                    if len(samples)>=64:break
                    pos=row.find(255,pos+1)
                if len(samples)>=64:break
    return dict(version=1,valid=outside==0,changed_rgba_pixels=changed,
        changed_inside=changed-outside,changed_outside=outside,allowed_pixels=allowed_pixels,
        outside_bbox=outside_bbox,outside_samples=samples,
        omitted_outside_samples=max(0,outside-len(samples)),
        note='Exact edit boundary only; does not judge appearance, object identity or state meaning.')
