"""Read selected files from an installed Source game's stock VPK archives."""
import struct
import zlib


def entries(vpk, wanted):
    tree=vpk.read_bytes()
    sig,ver,size=struct.unpack_from('<III',tree)
    if sig!=0x55aa1234 or ver not in (1,2):
        raise ValueError('无法识别游戏索引 '+str(vpk))
    cursor=12 if ver==1 else 28
    data_start=cursor+size
    def word():
        nonlocal cursor
        end=tree.index(b'\0',cursor,data_start)
        value=tree[cursor:end]
        cursor=end+1
        return value
    while ext:=word():
        while directory:=word():
            prefix=directory+b'/' if directory!=b' ' else b''
            while stem:=word():
                crc,pre,archive,start,length,term=struct.unpack_from('<IHHIIH',tree,cursor)
                cursor+=18
                key=(prefix+stem+b'.'+ext).lower()
                if key in wanted:
                    data=tree[cursor:cursor+pre]
                    if length:
                        if archive==32767:
                            data+=tree[data_start+start:data_start+start+length]
                        else:
                            with vpk.with_name(f'pak01_{archive:03d}.vpk').open('rb') as stream:
                                stream.seek(start)
                                data+=stream.read(length)
                    if term!=65535 or len(data)!=pre+length or zlib.crc32(data)!=crc:
                        raise ValueError('游戏包数据校验失败 '+key.decode())
                    yield key,data
                cursor+=pre


def read_files(game, paths):
    wanted={name.lower().encode('ascii'):name for name in paths}
    found={}
    for layer in ('update','left4dead2_dlc3','left4dead2_dlc2','left4dead2_dlc1','left4dead2'):
        vpk=game/layer/'pak01_dir.vpk'
        if not vpk.is_file():
            continue
        for key,data in entries(vpk,wanted):
            found[wanted.pop(key)]=data
            if not wanted:
                return found
    raise FileNotFoundError('未找到原版资源 '+', '.join(wanted.values()))
