"""Offline test image for Komodo only. No device I/O or deployment."""
from pathlib import Path
import hashlib,subprocess,tempfile,sys,struct

OUT=Path(__file__).resolve().parent.parent/".build/display"
BASE=Path.home()/"komodo-work"
D=BASE/"downloads"
MK=D/"tools/mkbootimg/mkbootimg.py"
AVB=D/"tools/avbtool.py"
KEY=D/"avb/testkey_rsa4096.pem"
REF=BASE/"kernel-omarchy/images-sleep3/boot.img"

def check(ok,label):
    if not ok: raise ValueError(label)
def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
def exec_ok(args,**kw):
    return subprocess.run(args,check=True,stdout=subprocess.PIPE,**kw).stdout
def unpack(path):
    data=path.read_bytes()
    check(len(data)==67108864 and data[:8]==b"ANDROID!" and data[40]==4,"boot format")
    size,rd=struct.unpack_from("<II",data,8)
    check(rd==0 and data[44]==0,"unexpected command line or ramdisk")
    return exec_ok(["lz4","-dq","-c"],input=data[4096:4096+size])

def package(kernel,td):
    img=td/"boot.img"
    z=td/"Image.lz4"
    exec_ok(["lz4","-l","-9","-f","-q",kernel,z])
    exec_ok([sys.executable,"-B",MK,"--header_version","4","--kernel",z,"--cmdline","","--output",img])
    exec_ok([sys.executable,"-I",AVB,"add_hash_footer","--image",img,"--partition_name","boot",
             "--partition_size","67108864","--algorithm","SHA256_RSA4096","--key",KEY,"--salt",digest(img),
             "--rollback_index","1793836800","--prop","com.android.build.boot.os_version:17",
             "--prop","com.android.build.boot.security_patch:2026-11-05"])
    exec_ok([sys.executable,"-I",AVB,"verify_image","--image",img,"--key",KEY])
    check(unpack(img)==kernel.read_bytes(),"incorrect kernel payload")
    return img

def main():
    for path,h in [(MK,"37d84b3d162e0bc62e36c1f4e1c63c85ea0caa9f29be023eb2f8efe006ad948c"),
                   (AVB,"1aa6f2b462aa67aa3fdf488bee83ab517de8ad9d8228c7b45c35267ab2cf6781"),
                   (KEY,"6a224754880a57ab9cbd308267cd157d94cf05a1c8cb851aec4090e045d24121"),
                   (REF,"aebf81b3021d479e70cb12449f26514fb6bb546c6d51145986c0e653597926d1")]:
        check(digest(path)==h,"tool, test key or reference mismatch")
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        td=Path(tmp)
        control=td/"base"
        control.write_bytes(unpack(REF))
        check(digest(package(control,td))==digest(REF),"baseline repack mismatch")
        print("boot #8 matched byte for byte")
        if sys.argv[1:]==["--reference-only"]: return
        img=OUT/"Image-display-test"
        check((OUT/"SHA256SUMS").read_text().split()==[digest(img),img.name],"build checksum")
        payload=img.read_bytes()
        check(b"#11 SMP PREEMPT " in payload and b"idle_scanout" in payload,"wrong build")
        test=package(img,td)
        dest=OUT/"komodo-11-display-test.img"
        test.replace(dest)
        line=f"{digest(dest)}  {dest.name}"
        (OUT/"BOOT-SHA256").write_text(line+"\n")
        print(line)

if __name__=="__main__": main()
