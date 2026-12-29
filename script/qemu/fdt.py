import struct
class Node:
    def __init__(self,name):
        self.name=name; self.props=[]; self.children=[]
    def prop(self,name):
        for k,v in self.props:
            if k==name: return v
        return None
    def set(self,name,val):
        for i,(k,v) in enumerate(self.props):
            if k==name: self.props[i]=(name,val); return
        self.props.append((name,val))
    def child(self,name):
        for c in self.children:
            if c.name==name: return c
        return None
    def add(self,name):
        c=Node(name); self.children.append(c); return c
    def find(self,path):
        if not path.startswith('/'): raise ValueError(path)
        parts=[p for p in path.split('/') if p]
        n=self
        for p in parts:
            c=n.child(p)
            if c is None: return None
            n=c
        return n
def align4(b): return b+b'\0'*((-len(b))%4)
def parse(data):
    magic,totalsize,off_struct,off_strings,off_rsvmap,version,last_comp,boot_cpuid,size_strings,size_struct=struct.unpack('>10I',data[:40])
    assert magic==0xd00dfeed,hex(magic)
    strings=data[off_strings:off_strings+size_strings]
    def getstr(o):
        e=strings.index(b'\0',o); return strings[o:e].decode()
    off=off_struct; stack=[Node('')]; root=None
    while True:
        tok,=struct.unpack('>I',data[off:off+4]); off+=4
        if tok==1:
            e=data.index(b'\0',off); name=data[off:e].decode(); off=align4(e+1) if False else (e+1+3)&~3
            # align absolute? fdt strings start at off; align off
            off=(e+1+3)&~3
            n=Node(name); stack[-1].children.append(n); stack.append(n)
            if name=='': root=n
        elif tok==2:
            stack.pop()
        elif tok==3:
            plen,=struct.unpack('>I',data[off:off+4]); off+=4
            noff,=struct.unpack('>I',data[off:off+4]); off+=4
            val=data[off:off+plen]; off=(off+plen+3)&~3
            stack[-1].props.append((getstr(noff),val))
        elif tok==4:
            continue
        elif tok==9:
            break
        else:
            raise ValueError('token %x at %x'%(tok,off-4))
    return root
def serialize(root):
    strings=bytearray(); strmap={}
    struct_=bytearray()
    nodes=[]
    def collect(n):
        nodes.append(n)
        for c in n.children: collect(c)
    collect(root)
    def str_off(s):
        if s not in strmap:
            strmap[s]=len(strings); strings.extend(s.encode()+b'\0')
        return strmap[s]
    def emit(n):
        net=n.name.encode()+b'\0'
        struct_.extend(struct.pack('>I',1)); struct_.extend(net); struct_.extend(b'\0'*((-len(struct_))%4))
        for k,v in n.props:
            struct_.extend(struct.pack('>III',3,len(v),str_off(k))); struct_.extend(v); struct_.extend(b'\0'*((-len(struct_))%4))
        for c in n.children: emit(c)
        struct_.extend(struct.pack('>I',2))
    emit(root)
    struct_.extend(struct.pack('>I',9))
    def align4b(b): return b+b'\0'*((-len(b))%4)
    struct_=align4b(struct_); strings=align4b(strings)
    rsv=bytes(16)  # terminator only
    off_rsv=40; off_struct=off_rsv+len(rsv); off_strings=off_struct+len(struct_)
    total=off_strings+len(strings)
    hdr=struct.pack('>10I',0xd00dfeed,total,off_struct,off_strings,off_rsv,17,16,0,len(strings),len(struct_))
    return hdr+rsv+bytes(struct_)+bytes(strings)
def u32(vals): return b''.join(struct.pack('>I',v) for v in vals)
def u64(vals): return b''.join(struct.pack('>Q',v) for v in vals)
