// SPDX-License-Identifier: MIT
// Local Qt/GLES fixture. Input is confined to the synthetic feed.
// No screen capture, input injection, personal files, IPC with the shell or network.
#include <QGuiApplication>
#include <QWindow>
#include <QOffscreenSurface>
#include <QOpenGLContext>
#include <QOpenGLFunctions>
#include <QOpenGLFramebufferObject>
#include <QOpenGLPaintDevice>
#include <QPainter>
#include <QFont>
#include <QLinearGradient>
#include <QImage>
#include <QPainterPath>
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <vector>

static constexpr int W = 1344, H = 2992, FPS = 60;
static constexpr long long second = 1000000000LL;
static long long now() {
    timespec t{};
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * second + t.tv_nsec;
}
static void waitFor(long long t) {
    timespec a{long(t / second), long(t % second)};
    while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &a, nullptr) == EINTR) {}
}
static void text(QPainter &p, int x, int y, const QString &s, int px, bool bold=false) {
    QFont f("Noto Sans");
    f.setPixelSize(px);
    f.setWeight(bold ? QFont::DemiBold : QFont::Normal);
    p.setFont(f);
    p.drawText(x,y,s);
}
// Prepare cached thumbnails and text like the already loaded part of a list.
static QImage story(int i) {
    static const char *names[] = {"Берег океана","Горный маршрут","Вечерний город",
                                  "На рассвете","Северный ветер","Дорога к озеру"};
    QImage im(1216, 830, QImage::Format_RGBA8888_Premultiplied);
    im.fill(QColor("#151c24"));
    QPainter p(&im);
    p.setRenderHint(QPainter::Antialiasing);
    p.setPen(Qt::NoPen);
    int hue = (i*53+174)%360;
    QLinearGradient sky(0,0,0,526);
    sky.setColorAt(0,QColor::fromHsv(hue,128,138));
    sky.setColorAt(1,QColor::fromHsv((hue+38)%360,65,235));
    p.fillRect(0,0,1216,526,sky);
    p.setBrush(QColor("#ffdeb1"));
    p.drawEllipse(QPoint(220+(i*169)%810,150+i*14),75,75);
    for(int j=0;j<5;j++) {
        QPainterPath path;
        path.moveTo(0,526);
        for(int x=0;x<=1216;x+=8)
            path.lineTo(x,235+52*j+49*std::sin(x*.006+i+j)+18*std::sin(x*.017-i+j));
        path.lineTo(1216,526);
        p.fillPath(path,QColor::fromHsv(hue,112,154-23*j));
    }
    p.setPen(QColor("#95cccf"));
    text(p,40,593,QString("МАРШРУТ  %1     /     %2 КМ").arg(i+1,2,10,QChar('0')).arg(3+2*i),32,true);
    p.setPen(QColor("#f0f6ff"));
    text(p,40,687,QString::fromUtf8(names[i]),65,true);
    p.setPen(QColor("#adc0cf"));
    text(p,40,766,QString("Заметки путешественника    ·    %1 мин").arg(2+i),40);
    return im;
}
static double ease(double x) {
    x=std::clamp(x,0.,1.);
    return x*x*(3-2*x);
}
static int render(const char *mode,int duration,bool visible,QOpenGLContext &gl,
                  QWindow &win, QOpenGLFramebufferObject *fbo, const std::vector<QImage> &tiles) {
    const bool still=std::strcmp(mode,"read")==0;
    const bool open=std::strcmp(mode,"open")==0;
    auto fn=gl.functions();
    QOpenGLPaintDevice device(W,H);
    std::vector<long long> costs,ends;
    auto start=now();
    int framesDue=duration*FPS, next=0, late=0;
    while(next<framesDue) {
        auto target=start+next*second/FPS;
        waitFor(target);
        QCoreApplication::processEvents();
        if(visible && (!win.isExposed() || !win.isActive())) return 6;
        long long begin=now();
        int k=std::max(next,int((begin-start)*FPS/second));
        if(k>=framesDue) break;
        double t=double(k)/FPS;
        // 1 s per swipe, accelerate, coast and decelerate, then reverse.
        double pos=std::fmod(t,4.);
        if(pos>2.) pos=4.-pos;
        double offset=std::floor(pos)+ease(pos-std::floor(pos));
        int y=still || open ? 0 : int(offset*1090);
        if(fbo && !fbo->bind()) return 7;
        {
            QPainter p(&device);
            if(!p.isActive()) return 8;
            p.fillRect(0,0,W,H,QColor("#0b1119"));
            for(int i=0;i<int(tiles.size());i++) {
                int top=304+i*884-y;
                if(top<H && top+830>190) p.drawImage(64,top,tiles[i]);
            }
            p.fillRect(0,0,W,235,QColor("#0b1119"));
            p.setPen(QColor("#f3f9ff"));
            text(p,64,159,"Путеводитель",76,true);
            p.setPen(QColor("#abcdca"));
            text(p,1024,154,"ЛЕНТА",40,true);
            if(open) {
                double a=.5-.5*std::cos(t*3.141592653589793);
                p.fillRect(0,0,W,H,QColor(4,8,16,int(162*a)));
                p.translate(0,(1.-a)*H);
                p.fillRect(0,0,W,H,QColor("#14212c"));
                p.drawImage(QRect(0,0,W,913),tiles[1],QRect(0,0,1216,826));
                p.setPen(Qt::white);
                text(p,68,1075,"О маршруте",72,true);
                for(int j=0;j<9;j++) {
                    p.setPen(QColor("#c6d5dd"));
                    text(p,70,1265+j*167,QString("Остановка %1").arg(j+1),48);
                    p.setPen(QColor("#84ddd0"));
                    text(p,962,1265+j*167,QString("%1 км").arg(1+j),44);
                    p.fillRect(70,1322+j*167,1190,2,QColor("#334553"));
                }
            }
        }
        fn->glFinish();
        if(fn->glGetError()!=GL_NO_ERROR) return 9;
        if(visible) gl.swapBuffers(&win);
        auto done=now();
        costs.push_back(done-begin);
        ends.push_back(done-start);
        late += done > start + (k+1)*second/FPS;
        next=k+1;
        if(still) break;
    }
    // A still page must continue responding to the Wayland compositor.
    if(visible && still) {
        while(now()<start+duration*second) {
            QCoreApplication::processEvents();
            if(!win.isExposed() || !win.isActive()) return 6;
            waitFor(std::min(start+duration*second,now()+second/20));
        }
    }
    waitFor(start+duration*second);
    auto elapsed=now()-start;
    if(costs.empty()) return 10;
    std::sort(costs.begin(),costs.end());
    auto percentile=[&](int p){return costs[(costs.size()*p+99)/100-1]/1e6;};
    int gaps=0;
    for(size_t i=1;i<ends.size();i++) gaps+=ends[i]-ends[i-1]>25000000;
    printf("{\"phase\":\"%s\",\"wall\":%.5f,\"renders\":%zu,\"p50\":%.3f,\"p95\":%.3f,"
           "\"p99\":%.3f,\"late\":%d,\"gaps25\":%d,\"skipped\":%d,\"first_ms\":%.3f}\n",
           mode,elapsed/1e9,costs.size(),percentile(50),percentile(95),percentile(99),
           late,gaps,still ? 0 : framesDue-int(costs.size()),ends.front()/1e6);
    fflush(stdout);
    return 0;
}
int main(int argc,char **argv) {
    QGuiApplication app(argc,argv);
    if(argc!=2 || (strcmp(argv[1],"--buffer") && strcmp(argv[1],"--window"))) return 2;
    bool visible=!strcmp(argv[1],"--window");
    QSurfaceFormat fmt;
    fmt.setRenderableType(QSurfaceFormat::OpenGLES);
    fmt.setVersion(3,0);
    fmt.setSwapInterval(1);
    QOpenGLContext gl;
    gl.setFormat(fmt);
    if(!gl.create()) return 3;
    QWindow win;
    QOffscreenSurface surface;
    if(visible) {
        win.setTitle("Путеводитель");
        win.setSurfaceType(QSurface::OpenGLSurface);
        win.setFormat(gl.format());
        win.showFullScreen();
        auto timeout=now()+3*second;
        while((!win.isExposed() || !win.isActive()) && now()<timeout)
            QCoreApplication::processEvents(QEventLoop::AllEvents,20);
        if(!win.isExposed() || !win.isActive() || win.size()*win.devicePixelRatio()!=QSize(W,H)) return 4;
    } else {
        surface.setFormat(gl.format());
        surface.create();
    }
    if(!gl.makeCurrent(visible ? static_cast<QSurface*>(&win) : static_cast<QSurface*>(&surface))) return 5;
    auto gpu=reinterpret_cast<const char*>(gl.functions()->glGetString(GL_RENDERER));
    if(!gpu || !std::strstr(gpu,"G715")) {fprintf(stderr,"Wrong GPU: %.80s\n",gpu ? gpu : "none");return 11;}
    std::unique_ptr<QOpenGLFramebufferObject> fbo;
    if(!visible) fbo=std::make_unique<QOpenGLFramebufferObject>(W,H,QOpenGLFramebufferObject::CombinedDepthStencil);
    std::vector<QImage> tiles;
    for(int i=0;i<6;i++) tiles.push_back(story(i));
    printf("{\"ready\":\"%s\",\"gpu\":\"G715\"}\n",argv[1]+2);
    fflush(stdout);
    char mode[16];
    int sec;
    while(scanf("%15s %d",mode,&sec)==2) {
        if(sec<1||sec>30||(strcmp(mode,"read")&&strcmp(mode,"scroll")&&strcmp(mode,"open"))) return 12;
        int rc=render(mode,sec,visible,gl,win,fbo.get(),tiles);
        if(rc) return rc;
    }
    return 0;
}
