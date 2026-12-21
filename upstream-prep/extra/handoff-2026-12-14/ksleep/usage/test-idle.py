"""Exercise actual built idle callbacks with simulated frame, DPMS and DRM state."""
from pathlib import Path
from tempfile import TemporaryDirectory
import os,subprocess
source=(Path(__file__).resolve().parent.parent/".build/idle/gs-decon.c").read_text()
def body(mark):
    at=source.index(mark)
    return source[at:source.index("\n}",at)+2]+"\n"
code=r"""
#include <stdbool.h>
#include <assert.h>
#include <stddef.h>
#define lockdep_assert_held(p) assert(*(p))
#define spin_lock(p) do { assert(!*(p)); *(p)=true; } while(0)
#define spin_unlock(p) do { assert(*(p)); *(p)=false; } while(0)
#define spin_lock_irqsave(p,f) do { (f)=1; spin_lock(p); } while(0)
#define spin_unlock_irqrestore(p,f) do { assert(f); spin_unlock(p); } while(0)
struct gs_decon {
 bool lock,idle_lock,idle_capable,idle_enabled,idle_source,has_master;
 bool idle_masked,trigger_masked,vblank_needed,flip_pending,event;
 unsigned int idle_frames;
};
struct drm_crtc {struct gs_decon *dev;};
#define drm_to_decon(x) (x)
static bool latched;
static void gs_decon_set_trigger(struct gs_decon *d,bool run) {
 assert(d->idle_lock);
 d->trigger_masked=!run;
}
static bool gs_decon_flip_latched(struct gs_decon *d, unsigned int delay) {
 assert(d->lock && d->idle_lock && !delay);
 return latched;
}
"""
for name in ("void gs_decon_idle_wake_locked","void gs_decon_idle_cancel",
             "void gs_decon_idle_frame_locked","int gs_decon_enable_vblank",
             "void gs_decon_disable_vblank"):
    code+=body("static "+name+"(")
code+=r"""
int main(void) {
 for(unsigned bits=0;bits<1024;bits++) {
  struct gs_decon d={
    .lock=true,.idle_capable=bits&1,.idle_enabled=bits&2,.has_master=bits&4,
    .idle_source=bits&8,.vblank_needed=bits&16,.flip_pending=bits&32,
    .event=bits&64,.trigger_masked=bits&128,.idle_frames=(bits&512)?5:4
  };
  struct drm_crtc crtc={&d};
  latched=bits&256;
  gs_decon_idle_frame_locked(&d);
  assert(d.idle_masked==(bits==783));
  if (d.idle_masked) {
   struct gs_decon tmp=d;
   gs_decon_idle_cancel(&tmp);
   assert(!tmp.idle_masked && !tmp.trigger_masked && !tmp.idle_source);
  }
  assert(!gs_decon_enable_vblank(&crtc));
  assert(!d.idle_masked && d.trigger_masked==!!(bits&128));
  gs_decon_disable_vblank(&crtc);
  gs_decon_idle_cancel(&d);
  assert(!d.idle_lock && d.lock && d.trigger_masked==!!(bits&128));
 }
 return 0;
}
"""
with TemporaryDirectory() as d:
    exe=Path(d)/"test"
    subprocess.run([os.getenv("CC","cc"),"-std=c11","-Werror","-Wall","-Wextra","-x","c","-","-o",str(exe)],input=code,text=True,check=True)
    subprocess.run([str(exe)],check=True)
print("1024 simulated combinations passed")
