"""Read the cooked color manager's FHairColorLUT arrays (FColor stored as BGRA)."""
import struct
import colorsys
from bp_assets.part_presets import extract, fname, names_from_header


def read_lut(data, names, field):
    def array_tag(name):
        return fname(names, name) + fname(names, "ArrayProperty")

    start = data.index(array_tag(field))
    size, index = struct.unpack_from("<ii", data, start + 16)
    inner = fname(names, "StructProperty") + bytes(1)
    if index or data[start+24:start+33] != inner or start+33+size > len(data):
        raise ValueError(f"Invalid {field} array")
    payload = data[start+33:start+33+size]
    row_count, = struct.unpack_from("<i", payload)
    if not 1 <= row_count <= 256:
        raise ValueError(f"Invalid {field} row count")
    rows = []
    pos = 4
    for _ in range(row_count):
        begin = payload.index(array_tag("Color"), pos)
        length, index = struct.unpack_from("<ii", payload, begin+16)
        end = begin+33+length
        if index or payload[begin+24:begin+33] != inner or end > len(payload):
            raise ValueError(f"Invalid color row in {field}")
        count, = struct.unpack_from("<i", payload, begin+33)
        # UE4 writes an inner struct tag before the packed FColor elements.
        tag = fname(names, "Color") + fname(names, "StructProperty")
        head = begin+37
        if not 1 <= count <= 256 or payload[head:head+16] != tag:
            raise ValueError(f"Invalid FColor tag in {field}")
        if payload[head+24:head+32] != fname(names,"Color") or head+49+4*count != end:
            raise ValueError(f"Unsupported FColor serialization in {field}")
        rows.append([(r,g,b) for b,g,r,_ in struct.iter_unpack("4B",payload[head+49:end])])
        pos = end
    return rows


def load_hair_tables(cache, exe, pak):
    name = "BP_CharaCreateColorManager"
    folder = cache / "part-presets"
    folder.mkdir(exist_ok=True)
    asset = extract([name],folder,exe,pak).get(name)
    if asset is None:
        return {}
    try:
        names = names_from_header(asset.read_bytes())
        data = asset.with_suffix(".uexp").read_bytes()
        tables = {field:read_lut(data,names,field) for field in ("HairBaseColorLUT","HairShadowColorLUT")}
        tables["tweaks"] = read_tweaks(data, names)
        return tables
    except (ValueError, OSError, struct.error) as exc:
        print(f"Hair color tables unavailable: {exc}", flush=True)
        return {}


def lookup(rows, part, channel):
    hue = part.get(f"parts_color_{channel}_id")
    value = part.get(f"parts_color_{channel}_v",0)
    if not isinstance(hue,int) or not isinstance(value,int) or not 0 <= hue < len(rows):
        return None
    row = rows[hue]
    if not 0 <= value < len(row):
        return None
    def linear(byte):
        s = byte / 255
        return s / 12.92 if s <= 0.04045 else ((s+0.055)/1.055)**2.4
    return tuple(linear(byte) for byte in row[value])

def read_tweaks(data, names):
    start = data.index(fname(names,"TweakHairColorChannelArray")+fname(names,"ArrayProperty"))
    size, = struct.unpack_from("<i",data,start+16)
    array = data[start+33:start+33+size]
    count, = struct.unpack_from("<i",array)
    if count != 4:
        raise ValueError("Unexpected hair channel count")
    rows = [[] for _ in range(count)]
    for field in ("SaturationScale","ValueScale","SaturationOffset","ValueOffset"):
        tag = fname(names,field)+fname(names,"FloatProperty")+struct.pack("<ii",4,0)+bytes(1)
        pos = 0
        for row in rows:
            pos = array.index(tag,pos)+len(tag)
            row.append(struct.unpack_from("<f",array,pos)[0])
    return rows


def hair_channels(tables, part, field):
    result = []
    for selection, tweak in ((1,0),(3,2),(3,3),(2,1)):
        rgb = lookup(tables[field],part,selection)
        if rgb is None:
            return None
        h,s,v = colorsys.rgb_to_hsv(*rgb)
        ss,vs,so,vo = tables["tweaks"][tweak]
        result.append(colorsys.hsv_to_rgb(h,min(1,max(0,s*ss+so)),min(1,max(0,v*vs+vo))))
    return result
