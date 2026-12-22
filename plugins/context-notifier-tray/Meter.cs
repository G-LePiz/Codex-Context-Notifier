using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Reflection;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Threading;
using System.Threading.Tasks;
using System.Globalization;
using Draw=System.Drawing;
using Forms=System.Windows.Forms;
using Shapes=System.Windows.Shapes;

namespace ContextNotifier {
 public partial class Tray {
    readonly DispatcherTimer hover=new DispatcherTimer { Interval=TimeSpan.FromMilliseconds(80) };
    readonly DispatcherTimer background=new DispatcherTimer { Interval=TimeSpan.FromSeconds(2) };
    Window mini;
    string version, iconKey, graphSid;
    Draw.Point hoverPoint;
    int hoverTicks, graphRequest;
    bool graphBusy;
    double[][] points;
    DateTime graphAt;
    string graphError, graphCompact;
    long? graphWindow, graphLimit;
    static bool Known(Sample d) { return d!=null && d.used>=0 && d.window>0; }
    static double Rate(Sample d) { return Known(d)?100.0*d.used.Value/d.window.Value:0; }
    static int Level(Sample d) {
        if(!Known(d))return -1;
        if(d.multi && d.limit.HasValue)
            return d.used>=d.urgent?2:d.used>=d.early?3:d.used>=d.caution?1:0;
        return (d.warning.HasValue?d.used>=d.warning:Rate(d)>=85)?2:Rate(d)>=70?1:0;
    }
    static string Tint(int level,bool day) {
        if(level<0)return day?"#465A74":"#BDCBDB";
        if(level==2)return day?"#BC2440":"#FF8799";
        if(level==3)return day?"#B44200":"#FF9852";
        if(level==1)return day?"#9D5000":"#FFB951";
        return day?"#0865C5":"#76C5FF";
    }
    static Draw.Icon NumberIcon(string number,int level) {
        using(var bmp=new Draw.Bitmap(32,32))
        using(var g=Draw.Graphics.FromImage(bmp))
        using(var brush=new Draw.SolidBrush(Draw.ColorTranslator.FromHtml(Tint(level,false))))
        using(var font=new Draw.Font("Segoe UI",number.Length>2?18:24,Draw.FontStyle.Bold,Draw.GraphicsUnit.Pixel))
        using(var format=new Draw.StringFormat(Draw.StringFormat.GenericTypographic)) {
            g.SmoothingMode=Draw.Drawing2D.SmoothingMode.AntiAlias;
            g.TextRenderingHint=Draw.Text.TextRenderingHint.AntiAliasGridFit;
            using(var shape=new Draw.Drawing2D.GraphicsPath()) {
                for(int i=0;i<4;i++)shape.AddArc(i==0||i==3?0:23,i<2?0:23,8,8,180+90*i,90);
                shape.CloseFigure();
                g.FillPath(brush,shape);
            }
            format.Alignment=Draw.StringAlignment.Center;
            format.LineAlignment=Draw.StringAlignment.Center;
            g.DrawString(number,font,Draw.Brushes.Black,16,15,format);
            IntPtr handle=bmp.GetHicon();
            try { using(var source=Draw.Icon.FromHandle(handle))return (Draw.Icon)source.Clone(); }
            finally { DestroyIcon(handle); }
        }
    }

    [StructLayout(LayoutKind.Sequential)]
    struct IconId { public int size; public IntPtr hwnd; public int id; public Guid guid; }
    [StructLayout(LayoutKind.Sequential)]
    struct Bounds { public int left,top,right,bottom; }
    [DllImport("shell32.dll")]
    static extern int Shell_NotifyIconGetRect(ref IconId key,out Bounds rect);
    [DllImport("user32.dll")]
    static extern IntPtr WindowFromPoint(Draw.Point pt);
    [DllImport("user32.dll")]
    static extern IntPtr GetAncestor(IntPtr hwnd,int flags);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)]
    static extern int GetClassName(IntPtr hwnd,System.Text.StringBuilder name,int count);

    // The .NET Framework NotifyIcon does not expose its native identifier.
    // Keep MouseMove as a fallback if the runtime changes its implementation.
    IconId nativeIcon;
    void WatchIcon() {
        const BindingFlags flags=BindingFlags.NonPublic|BindingFlags.Instance;
        var type=typeof(Forms.NotifyIcon);
        var window=type.GetField("window",flags);
        var id=type.GetField("id",flags);
        if(window==null || id==null)return;
        var host=window.GetValue(icon) as Forms.NativeWindow;
        if(host==null || id.FieldType!=typeof(int))return;
        nativeIcon=new IconId { size=Marshal.SizeOf(typeof(IconId)),hwnd=host.Handle,id=(int)id.GetValue(icon) };
        hover.Start();
    }
    bool OverIcon(Draw.Point p) {
        if(nativeIcon.hwnd==IntPtr.Zero)
            return Math.Abs(p.X-hoverPoint.X)<=18 && Math.Abs(p.Y-hoverPoint.Y)<=18;
        Bounds rect;
        if(Shell_NotifyIconGetRect(ref nativeIcon,out rect)!=0)
            return hoverTicks>0 && Math.Abs(p.X-hoverPoint.X)<=18 && Math.Abs(p.Y-hoverPoint.Y)<=18;
        if(
           p.X<rect.left || p.X>=rect.right || p.Y<rect.top || p.Y>=rect.bottom)return false;
        var name=new System.Text.StringBuilder(128);
        GetClassName(GetAncestor(WindowFromPoint(p),2),name,name.Capacity);
        string cls=name.ToString();
        return cls=="Shell_TrayWnd" || cls=="Shell_SecondaryTrayWnd" ||
               cls=="TopLevelWindowForOverflowXamlIsland" || cls=="NotifyIconOverflowWindow";
    }
    [StructLayout(LayoutKind.Sequential)]
    struct LastInput { public uint size, tick; }
    [DllImport("user32.dll")]
    static extern bool GetLastInputInfo(ref LastInput info);
    static bool IdleDesktop() {
        var info=new LastInput { size=(uint)Marshal.SizeOf(typeof(LastInput)) };
        return GetLastInputInfo(ref info) && unchecked((uint)Environment.TickCount-info.tick)>=120000;
    }
    int idleTicks, outsideTicks;
    void StartMeter(string label) {
        version=label;
        mini=(Window)System.Windows.Markup.XamlReader.Parse(File.ReadAllText(Path.Combine(dir,"Mini.xaml")));
        InitAnalysis();
        mini.SourceInitialized+=delegate { SetTextDpi(mini,VisualTreeHelper.GetDpi(mini)); };
        mini.DpiChanged+=(s,e)=>SetTextDpi(mini,e.NewDpi);
        mini.MouseLeftButtonUp+=delegate { EndHover(); Show(); };
        icon.MouseMove+=delegate {
            if(win.IsVisible || icon.ContextMenuStrip.Visible || hoverTicks>0)return;
            hoverPoint=Forms.Cursor.Position;
            hoverTicks=1;
            hover.Start();
        };
        icon.MouseDown+=delegate { EndHover(); };
        var normalHover=TimeSpan.FromMilliseconds(240);
        var ecoHover=TimeSpan.FromMilliseconds(400);
        var activeHover=TimeSpan.FromMilliseconds(80);
        hover.Tick+=delegate {
            var idleHover=options.eco?ecoHover:normalHover;
            var p=Forms.Cursor.Position;
            // Showing the preview can dismiss the Windows overflow island.
            // Keep it alive at the original pointer until the user moves away.
            bool near=widget!=null && widget.IsVisible ? OverWidget(p) : mini.IsVisible ?
                Math.Abs(p.X-hoverPoint.X)<=18 && Math.Abs(p.Y-hoverPoint.Y)<=18 : OverIcon(p);
            // Allow the pointer to cross the transparent margin to the range buttons.
            if(near || mini.IsMouseOver)outsideTicks=0;
            else if(mini.IsVisible && !win.IsVisible && !icon.ContextMenuStrip.Visible && ++outsideTicks<5)return;
            if(win.IsVisible || icon.ContextMenuStrip.Visible || (!near && !mini.IsMouseOver)) {
                if(hoverTicks!=0 || mini.IsVisible)EndHover();
                if(hover.Interval!=idleHover)hover.Interval=idleHover;
                return;
            }
            if(hover.Interval!=activeHover)hover.Interval=activeHover;
            if(hoverTicks==0)hoverPoint=p;
            if(hoverTicks<3 && ++hoverTicks==3)ShowMini();
        };
        background.Tick+=delegate {
            if(win.IsVisible || updating || disposed || DeferSnapshot())return;
            bool idle=!mini.IsVisible && IdleDesktop();
            var interval=TimeSpan.FromSeconds(PollSeconds(options.eco,true,!idle && SelectionKey=="@screen"));
            if(background.Interval!=interval)background.Interval=interval;
            if(idle && ++idleTicks<3)return;
            idleTicks=0;
            Request("snapshot "+SelectionKey,r=>{
                if(!win.IsVisible)UpdateMeter(ResolveReading(r));
            });
        };
        background.Start();
        UpdateMeter(null);
    }
    bool previewActive;
    static int PollSeconds(bool eco,bool backgroundMode,bool follow) {
        if(!follow)return 5;
        return backgroundMode?(eco?5:2):(eco?3:1);
    }
    void EndHover() {
        if(nativeIcon.hwnd==IntPtr.Zero && widget==null)hover.Stop();
        hoverTicks=0;
        if(mini.IsVisible)mini.Hide();
        if(previewActive) {
            previewActive=false;
            ((Canvas)mini.FindName("Chart")).Children.Clear();
        }
        icon.Text=IconTitle();
    }
    Sample reading;
    string IconTitle() {
        return "컨텍스트 알림 "+version+(delayed?" · 조회 지연":"")+(Known(reading)?" · "+Rate(reading).ToString("0.0")+"%":"");
    }
    void UpdateMeter(Sample sample) {
        reading=sample;
        PaintWidget();
        int level=Level(sample);
        string number=Known(sample)?Math.Min(100,Math.Floor(Rate(sample))).ToString("0"):"—";
        string key=level+"/"+number;
        if(key!=iconKey) {
            var prior=icon.Icon;
            icon.Icon=NumberIcon(number,level);
            if(prior!=null)prior.Dispose();
            iconKey=key;
        }
        if(!mini.IsVisible) { if(icon.Text!=IconTitle())icon.Text=IconTitle(); }
        else PaintMini();
    }
    TextBlock Label(string name) { return (TextBlock)mini.FindName(name); }
    void ShowMini() {
        previewActive=true;
        icon.Text="";
        PaintMini();
        mini.Opacity=0;
        mini.Show();
        PositionMini();
        mini.Opacity=1;
    }
    void PositionMini() {
        mini.UpdateLayout();
        var screen=Forms.Screen.FromPoint(hoverPoint).WorkingArea;
        var scale=PresentationSource.FromVisual(mini).CompositionTarget.TransformFromDevice;
        var start=scale.Transform(new Point(screen.Left,screen.Top));
        var end=scale.Transform(new Point(screen.Right,screen.Bottom));
        var mouse=scale.Transform(new Point(hoverPoint.X,hoverPoint.Y));
        mini.Left=Math.Max(start.X,Math.Min(mouse.X-mini.ActualWidth/2,end.X-mini.ActualWidth));
        double top=mouse.Y-mini.ActualHeight-6;
        if(top<start.Y)top=mouse.Y+6;
        mini.Top=Math.Max(start.Y,Math.Min(top,end.Y-mini.ActualHeight));
    }
    void PaintMini() {
        var d=reading;
        bool day=IsLight();
        int level=Level(d);
        var r=mini.Resources;
        r["Panel"]=day?Gradient("#F7FBFF","#E9F1FB"):Gradient("#1E2B3F","#121C2B");
        r["Ink"]=ColorOf(day?"#11223C":"#F2F7FF");
        r["Muted"]=ColorOf(day?"#415673":"#B7C9DE");
        r["Line"]=ColorOf(day?"#26172E4A":"#35C6DFFF");
        r["Tint"]=ColorOf(Tint(level,day));
        Label("Chat").Text=d==null?"컨텍스트 알림":d.title;
        var hint=Label("MiniAdvice");
        hint.Visibility=d==null || String.IsNullOrEmpty(d.advice)?Visibility.Collapsed:Visibility.Visible;
        hint.Text=d==null || String.IsNullOrEmpty(d.advice)?"":"최근 요청   "+d.Requested()+"\n추천 설정   "+d.Suggested()+(String.IsNullOrEmpty(d.advicePolicy)?"":"  ("+d.advicePolicy+" 정책)");
        var confidence=Label("MiniConfidence");
        confidence.Text=d==null || delayed || String.IsNullOrEmpty(d.advice) || String.IsNullOrEmpty(d.adviceConfidence)
            ? "" : "추천 신뢰도 "+d.adviceConfidence+(String.IsNullOrEmpty(d.adviceComparison)?"":"  ·  "+d.adviceComparison);
        confidence.Visibility=confidence.Text==""?Visibility.Collapsed:Visibility.Visible;
        Label("Badge").Text=delayed?"조회 지연":level<0?"측정 대기":level==2?"압축 임박":level==3?"경고":level==1?"주의":"여유";
        Label("Rate").Text=Known(d)?Rate(d).ToString("0.0",CultureInfo.InvariantCulture)+"%":"—";
        Label("Tokens").Text=Known(d)?Num(d.used)+" / "+Num(d.window):"";
        ((Border)mini.FindName("Meter")).Width=294*Math.Min(1,Rate(d)/100);
        Label("Remaining").Text=delayed?(d==null?"자동으로 다시 시도합니다":"마지막 측정  "+Ago(d.time)):d==null?"채팅에서 한 번 대화해 주세요":d.limit.HasValue && Known(d)?
            "예상 압축까지 "+Delta(d.limit,d.used)+" 토큰":"컨텍스트 여유  "+Delta(d.window,d.used)+" 토큰";
        LoadGraph(d);
    }
    void LoadGraph(Sample d) {
        string sid=d==null?null:d.sid;
        if(sid!=graphSid || (d!=null && (graphCompact!=d.compact || graphWindow!=d.window || graphLimit!=d.limit))) {
            graphCompact=d==null?null:d.compact;
            graphWindow=d==null?null:d.window;
            graphLimit=d==null?null:d.limit;
            graphSid=sid; report=null; points=null; graphAt=DateTime.MinValue; graphError=null;
            graphRequest++; graphBusy=false;
        }
        if(sid!=null && !graphBusy && (DateTime.UtcNow-graphAt).TotalSeconds>=(options.eco?30:15)) {
            int request=++graphRequest;
            graphBusy=true;
            Task.Run(()=>Ask(sid,true)).ContinueWith(t=>{
                var result=t.IsFaulted?null:t.Result;
                if(t.IsFaulted)GC.KeepAlive(t.Exception);
                if(disposed)return;
                win.Dispatcher.BeginInvoke(new Action(()=>{
                    if(disposed || request!=graphRequest)return;
                    graphBusy=false;
                    graphAt=DateTime.UtcNow;
                    report=result;
                    points=result==null?null:result.points;
                    graphError=points==null?"기록을 읽지 못했습니다":null;
                    if(mini.IsVisible || analysisOpen)DrawGraph();
                }));
            });
        }
        DrawGraph();
    }
    void Plot(Window panel, int span) {
        var chart=(Canvas)panel.FindName("Chart");
        chart.Children.Clear();
        var accent=(Brush)panel.Resources[panel==mini?"Tint":"Accent"];
        foreach(double y in new[]{3.5,39.5,74.5})
            chart.Children.Add(new Shapes.Line { X1=0,X2=294,Y1=y,Y2=y,Stroke=(Brush)panel.Resources["Line"],StrokeThickness=1 });
        double now=DateTimeOffset.UtcNow.ToUnixTimeSeconds();
        double lastTime=0,peak=-1,segment=-1;
        Point last=new Point();
        int count=0;
        if(points!=null)foreach(var point in points) {
            if(point[0]<now-span || point[0]>now)continue;
            var pos=new Point(4+286*(1-(now-point[0])/span),74-70*point[1]/100);
            peak=Math.Max(peak,point[1]);
            var group=point.Length>2?point[2]:0;
            if(point[0]-lastTime<=3600 && segment==group) {
                var poly=new Shapes.Polygon { Fill=accent,Opacity=.12 };
                poly.Points.Add(new Point(last.X,75));poly.Points.Add(last);
                poly.Points.Add(pos);poly.Points.Add(new Point(pos.X,75));
                chart.Children.Add(poly);
                chart.Children.Add(new Shapes.Line { X1=last.X,Y1=last.Y,X2=pos.X,Y2=pos.Y,Stroke=accent,StrokeThickness=2 });
            }
            Dot(chart,pos,accent,3);
            last=pos;lastTime=point[0];segment=group;count++;
        }
        if(count>0)Dot(chart,last,accent,7);
        ((TextBlock)panel.FindName(panel==mini?"Peak":"High")).Text=count>0?"최고 "+peak.ToString("0.0")+"%":"";
        ((TextBlock)panel.FindName("Hint")).Text=count>0?"":graphBusy?"기록을 읽는 중…":graphError??"이 기간의 측정 기록이 없습니다";
    }
    static void Dot(Canvas chart,Point p,Brush color,double size) {
        var dot=new Shapes.Ellipse { Width=size,Height=size,Fill=color };
        Canvas.SetLeft(dot,p.X-size/2); Canvas.SetTop(dot,p.Y-size/2);
        chart.Children.Add(dot);
    }
 }
}
