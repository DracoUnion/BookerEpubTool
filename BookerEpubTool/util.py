import zlib
import requests
import zipfile
from io import BytesIO
import re
import subprocess as subp
from os import path
import os
import sys
import hashlib
import ctypes
import tempfile
import uuid
import yaml
import json
from pyquery import PyQuery as pq
from typing import *
from pydantic import BaseModel, parse_obj_as, ValidationError

FDict = Dict[str, bytes]
OpfDict = Dict[str, Any]
NcxDict = Dict[str, Any]

def read_zip(fname: str) -> FDict:
    bio = BytesIO(open(fname, 'rb').read())
    zip = zipfile.ZipFile(bio, 'r')
    fdict = {n:zip.read(n) for n in zip.namelist()}
    zip.close()
    return fdict

def write_zip(fname: str, fdict: FDict):
    bio = BytesIO()
    zip = zipfile.ZipFile(bio, 'w', zipfile.ZIP_DEFLATED)
    for name, data in fdict.items():
        zip.writestr(name, data)
    zip.close()
    open(fname, 'wb').write(bio.getvalue())

def convert_to_epub(fname):
    nfname = re.sub(r'\.\w+$', '', fname) + '.epub'
    print(f'{fname} => {nfname}')
    subp.Popen(f'ebook-convert "{fname}" "{nfname}"', 
        shell=True, stdin=subp.PIPE, stdout=subp.PIPE).communicate()
    if not path.exists(nfname):
        raise FileNotFoundError(f'{nfname} not found')
    return nfname

def rm_xml_header(html: str) -> str:
    html = re.sub(r'<\?xml[^>]*\?>', '', html)
    html = re.sub(r'xmlns(:\w+)?=".+?"', '', html)
    html = re.sub(r'</?\w+', lambda m: m.group().lower(), html)
    return html

def parse_opf(opf: str, base: str) -> OpfDict:
    opf = rm_xml_header(opf)
    rt = pq(opf)
    
    el_meta = rt.find('metadata')
    meta = {}
    for el in el_meta.children():
        el = pq(el)
        tagname = el[0].tag
        if tagname == 'meta':
            name, content = el.attr('name'), el.attr('content')
            if name and content:
                meta[name] = content
        else:
            meta[tagname] = el.text() or ''
    
    el_assets = rt.find('item')
    items = {}
    for el in el_assets:
        el = pq(el)
        id_, href = el.attr('id'), el.attr('href')
        if id_ and href:
            items[id_] = path.join(base, href).replace('\\', '/')
    if 'ncxtoc' in items:
        items['ncx'] = items['ncxtoc']
        del items['ncxtoc']
    if 'ncx' not in items and \
       'OEBPS/toc.ncx' in items.values():
        items['ncx'] = 'OEBPS/toc.ncx'
    
    refs = []
    el_refs = rt.find('itemref')
    for el in el_refs:
        idref = pq(el).attr('idref')
        if idref: refs.append(idref)
    return {
        'meta': meta,
        'items': items,
        'refs': refs,
    }

def parse_ncx(ncx: str, base: str) -> NcxDict:
    ncx = ncx.replace('ncx:', '')
    ncx = rm_xml_header(ncx)
    rt = pq(ncx)

    el_metas = rt('head>meta')
    meta = {}
    for el in el_metas:
        el = pq(el)
        name, content = el.attr('name'), el.attr('content')
        if name and content:
            meta[name] = content
    el_title = rt('doctitle>text')
    title = el_title.text() or ''

    nav = []
    el_navpts = rt('navpoint')
    for el in el_navpts:
        el = pq(el)
        id_, order = el.attr('id'), el.attr('playOrder')
        if not (id_ and order): continue
        el_text = el.children('navlabel').children('text')
        el_cont = el.children('content')
        if not (len(el_text) and len(el_cont)): 
            continue
        text, src = el_text.text(), el_cont.attr('src')
        if not (text and src): continue
        el_parent = el.parent()
        parent_id = el_parent.attr('id')  \
                    if el_parent.is_('navpoint') else ''
        nav.append({
            'id': id_,
            'parent': parent_id,
            'order': int(order, 16),
            'title': text.strip(),
            'src': path.join(base, src).replace('\\', '/'),
            'level': get_nav_lv(el),
        })
    nav.sort(key=lambda it: it['order'])

    return {
        'meta': meta,
        'title': title,
        'nav': nav
    }


def get_nav_lv(el_nav):
    cnt = 0
    while el_nav and el_nav.is_('navpoint'):
        cnt += 1
        el_nav = el_nav.parent()
    return cnt

def read_opf_ncx(fdict: Dict[str, bytes]) -> Tuple[OpfDict, NcxDict]:
    meta_path = 'META-INF/container.xml'
    if meta_path not in fdict:
        raise ValueError(f'找不到 META 文件 [{meta_path}]') 
    meta = rm_xml_header(fdict[meta_path].decode('utf-8'))
    opf_path = pq(meta).find('rootfile').attr('full-path') or ''
    if not opf_path:
        raise ValueError(f'无法获取 OPF 文件路径')
    if opf_path not in fdict:
        raise ValueError(f'找不到 OPF 文件 [{opf_path}]')
    opf = fdict[opf_path].decode('utf-8')
    opf = parse_opf(opf, path.dirname(opf_path))
    if 'ncx' not in opf['items']:
        raise ValueError('无法获取 NCX 文件路径')
    ncx_path = opf['items']['ncx']
    if ncx_path not in fdict:
        raise ValueError(f'找不到 NCX 文件 [{ncx_path}]')
    ncx = fdict[ncx_path].decode('utf8')
    ncx = parse_ncx(ncx, path.dirname(ncx_path))
    return (opf, ncx)

def get_opf_text_fnames(opf):
    refs = opf['refs']
    id_map = opf['items']
    return [
        id_map[id]
        for id in refs
        if id in id_map
    ]

def extname(fname):
    m = re.search(r'\.(\w+)$', fname.lower())
    return m.group(1) if m else ''

# ── GPT 翻译相关工具（自 BookerGptTool 迁移）──────────────────────

def md5(text: str):
    return hashlib.md5(text.encode('utf8')).hexdigest()

def gen_objs_md5(*args):
    args = [
        o if isinstance(o, str) else
            json_dump_model(o)
        for o in args
    ]
    return '_'.join(md5(o) for o in args)

def get_md_title(text):
    RE_TITLE = r'^#+\x20+(.+?)$'
    m = re.search(RE_TITLE, text, flags=re.M)
    if not m:
        return None, (None, None)
    return m.group(1).strip(), m.span(1)

def epub2html_pandoc(epub):
    fname = path.join(tempfile.gettempdir(), uuid.uuid4().hex + '.epub')
    ofname = fname[:-5] + '.html'
    open(fname, 'wb').write(epub)
    subp.Popen(['pandoc', fname, '-o', ofname]).communicate()
    html = open(ofname, encoding='utf8').read()
    os.remove(fname)
    os.remove(ofname)
    return html

def to_kebab(name: str) -> str:
    """将技能名转为 kebab-case slug"""
    s = re.sub(r"[^\w\s一-鿿\-]", "", name)
    s = re.sub(r"[\s_]+", "-", s).strip("-").lower()
    return s[:60] or "unnamed"

def render_prompt(prompt: str, **kw):
    return re.sub(r"{(\w+)}", lambda g: kw.get(g.group(1), g.group(0)), prompt)

def group_chunks(chunks, limit=8000):
    groups = ['']
    for c in chunks:
        if len(groups[-1]) +  len(c) + 2 > limit:
            groups.append(c)
        else:
            groups[-1] += '\n\n' + c
    groups = [g for g in groups if g]
    return groups

def split_md_lines(md):
    lines = md.split('\n')
    res = []
    in_code = False
    code = ''
    for l in lines:
        if '```' in l:
            if in_code:
                # 结尾
                code += l
                res.append(code)
                code = ''
            else:
                # 开头
                code += l + '\n'
            in_code = not in_code
        elif not in_code:
            if l.strip(): res.append(l)
        elif in_code:
            code += l + '\n'
    # 处理结尾缺失情况：
    if code:
        res.append(code + '```')
    return res

ext_code_block = lambda s: re.search(r'```\w*([\s\S]+)```', s).group(1)
ext_cont_block = lambda s: re.search(r'\[content\]([\s\S]+)\[/content\]', s).group(1)

def malloc_trim_linux():
    if sys.platform == 'linux':
        libc = ctypes.CDLL("libc.so.6")
        libc.malloc_trim(0)

def _to_serializable(obj):
    """将对象（含 pydantic 模型/嵌套列表）递归转换为可 JSON/YAML 序列化的数据。"""
    if isinstance(obj, BaseModel):
        return obj.model_dump()
    if isinstance(obj, list):
        return [_to_serializable(it) for it in obj]
    return obj

def json_dump_model(obj) -> str:
    """将对象（含 pydantic 模型/列表/嵌套列表）序列化为 JSON 字符串。"""
    return json.dumps(_to_serializable(obj), ensure_ascii=False)

def write_text(fname: str, text: str, append: bool = False) -> None:
    """将 text 以 UTF-8 写入 fname（自动创建父目录）。"""
    os.makedirs(path.dirname(fname), exist_ok=True)
    open(fname, 'a' if append else 'w', encoding='utf8').write(text)

def read_text(fname: str) -> str:
    """以 UTF-8 读取 fname 的文本内容。"""
    if not path.isfile(fname):
        return None
    text = open(fname, encoding='utf8').read()
    chs = set(text)
    # 避免读取损坏的数据
    if len(chs) == 1 and '\x00' in chs:
        text = ""
    return text

def write_yaml_model(fname: str, obj: Any) -> None:
    """将对象（含 pydantic 模型/列表/嵌套列表）以 YAML 形式写入 fname。"""
    obj = _to_serializable(obj)
    os.makedirs(path.dirname(fname), exist_ok=True)
    with open(fname, 'w', encoding='utf8') as f:
        yaml.safe_dump(obj, f, allow_unicode=True, sort_keys=False)

def read_yaml_model(fname: str, model: Optional[Type[BaseModel]]):
    """从 fname 读取 YAML 并解析为指定 pydantic 模型；文件缺失或损坏时返回 None。"""
    if not path.isfile(fname) or not path.getsize(fname):
        return None
    try:
        data = yaml.safe_load(open(fname, encoding='utf8').read())
        return parse_obj_as(model, data) if model else data
    except yaml.error.YAMLError:
        return None
    except ValidationError:
        return None

def request_retry(method, url, retry=10, check_status=False, **kw):
    kw.setdefault('timeout', 10)
    for i in range(retry):
        try:
            r = requests.request(method, url, **kw)
            if check_status: r.raise_for_status()
            return r
        except KeyboardInterrupt as e:
            raise e
        except Exception as e:
            print(f'{url} retry {i}')
            if i == retry - 1: raise e

def prdict(pr):
    return None if pr is None \
           else {'http': pr, 'https': pr}

def size_str_to_int(s):
    factor_map = {
        '' :   1,
        'k':   1 << 10,
        'm':   1 << 20,
        'g':   1 << 30,
        't':   1 << 40,
        'p':   1 << 50,
        'e':   1 << 60,
        'z':   1 << 60,
        'y':   1 << 70,
        'b':   1 << 80,
        'n':   1 << 90,
        'd':   1 << 100,
        'c':   1 << 110,
        'x':   1 << 120,
    }
    suf = ''.join(factor_map.keys())
    m = re.search(r'^(\d+(?:\.\d+)?)([' + suf + r']?)$', s.lower())
    if not m: return -1
    base = float(m.group(1))
    
    factor = factor_map[m.group(2)]
    return int(base * factor)
    
def comp_size(text):
    return len(zlib.compress(text.encode('utf8')))
    
d = lambda name: path.join(path.dirname(__file__), name) 

def fname_escape(name):
    return re.sub(r'\\|\/|:|\*|\?|"|<|>|\|', '-', name)

is_img = lambda s: re.search(r'\.(jpg|jpeg|gif|png|bmp|webp|tiff)$', s)



# ── 文生图/图生图 尺寸换算 + 后端分发（--tti-type） ─────────────
# OpenAIClient 用 size(WxH)；SeedanceClient 用 宽高比+档位。用统一表（seedance._IMAGE_SIZE_TABLE）
# 提供两个方向换算，供按 --tti-type 在两个后端间分发。

def size_to_ratio_resolution(size, default_res='2k'):
    """'WxH' 像素串 → (宽高比, 分辨率档位)。无法解析时回退 ('16:9', norm(default_res))。"""
    from .seedance import _size_to_ratio_res
    return _size_to_ratio_res(size, default_res)


def ratio_resolution_to_size(ratio, resolution='1080p'):
    """(宽高比, 分辨率档位) → 'WxH'。未知宽高比回退该档 16:9。"""
    from .seedance import _ratio_res_to_size
    return _ratio_res_to_size(ratio, resolution)


def create_tti_client(args):
    """按 --tti-type（默认 env TTI_API_TYPE）选 TTI/ITI 后端，返回统一接口的客户端。

    - 'seedance'：_SeedanceTTIAdapter(SeedanceClient)；size(WxH) 经 size_to_ratio_resolution
      换算成 宽高比/档位 后再调 SeedanceClient。
    - 'minimax'：MinimaxClient（MiniMax H3-Image，/api/minimax/v2 异步生图），size(WxH) 直传。ref_imgs 可传 bytes（自动转 data URI）。
    - 其它（默认）：OpenAIClient（size 直传）。
    两者都提供 call_tti_retry / call_iti_retry（size 版，与 OpenAIClient 同签名）。
    """
    tti_type = (getattr(args, 'tti_type', 'openai') or 'openai').lower()
    if tti_type == 'seedance':
        from .seedance import SeedanceClient, DEFAULT_BASE_URL
        key = (getattr(args, 'ttv_key', None)
               or os.environ.get('SEEDANCE_API_KEY')
               or getattr(args, 'tti_key', None))
        host = (getattr(args, 'ttv_host', None)
                or os.environ.get('SEEDANCE_BASE_URL')
                or getattr(args, 'tti_host', None)
                or DEFAULT_BASE_URL)
        model = (getattr(args, 'ttv_model', None)
                 or getattr(args, 'tti_model', None) or 'seedance-2.0')
        return _SeedanceTTIAdapter(SeedanceClient(api_key=key, base_url=host, model=model))
    if tti_type == 'minimax':
        from .minimax import MinimaxClient, DEFAULT_BASE_URL
        key = getattr(args, 'tti_key', None)
        host = getattr(args, 'tti_host', None) or DEFAULT_BASE_URL
        model = getattr(args, 'tti_model', None) or 'MiniMax-H3-Image'
        return MinimaxClient(api_key=key, base_url=host, model=model)
    from .openai import OpenAIClient
    return OpenAIClient(api_key=getattr(args, 'tti_key', None),
                        base_url=getattr(args, 'tti_host', None))


class _SeedanceTTIAdapter:
    """把 SeedanceClient 包装成 OpenAI 式 size 接口：size(WxH) 经 size_to_ratio_resolution
    转 宽高比/档位 后再调用；ref_imgs（bytes/路径）经方舟 image 字段传入。"""

    def __init__(self, client):
        self._c = client

    def call_tti_retry(self, text, model_name=None, size=None, retry=10, nothrow=True):
        ratio, res = size_to_ratio_resolution(size)
        return self._c.call_tti_retry(text, model_name, ratio=ratio, resolution=res,
                                      retry=retry, nothrow=nothrow)

    def call_iti_retry(self, text, model_name=None, ref_imgs=None, size=None,
                       retry=10, nothrow=True):
        ratio, res = size_to_ratio_resolution(size)
        return self._c.call_iti_retry(text, model_name, ref_imgs, ratio=ratio, resolution=res,
                                      retry=retry, nothrow=nothrow)

def create_ttv_client(args):
    """按 --ttv-type（默认 env TTV_API_TYPE，缺省 'seedance'）选 TTV（图生视频）后端。

    - 'minimax'：MinimaxClient（metaso 原生 H3 视频协议 /video_generation +
      /query/video_generation/{id}，参考音频 data URI 可用）；base 复用 TTI
      （minimax 原生根）地址，未设时回退 -vh/--ttv-host，再缺省 metaso 根。
    - 其它（默认 'seedance'）：SeedanceClient（Ark 兼容协议），等价
      seedance.create_client_from_args。
    返回的客户端都提供 call_ttv_retry（一步式图生视频，dest_path 给出时返回
    本地路径）与 create_video_task/wait_video_task/download_video（可续跑）。
    """
    ttv_type = (getattr(args, 'ttv_type', 'seedance') or 'seedance').lower()
    if ttv_type == 'minimax':
        from .minimax import MinimaxClient, DEFAULT_BASE_URL
        key = (getattr(args, 'ttv_key', None)
               or getattr(args, 'tti_key', None)
               or os.environ.get('SEEDANCE_API_KEY'))
        host = (getattr(args, 'tti_host', None)
                or getattr(args, 'ttv_host', None)
                or DEFAULT_BASE_URL)
        model = getattr(args, 'ttv_model', None) or 'MiniMax-H3'
        return MinimaxClient(api_key=key, base_url=host, model=model)
    from .seedance import create_client_from_args
    return create_client_from_args(args)
