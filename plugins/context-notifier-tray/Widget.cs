using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Threading;
using Microsoft.Win32;
using Draw=System.Drawing;
using Forms=System.Windows.Forms;

namespace ContextNotifier {
 public partial class Tray {
    Window widget;
    readonly DispatcherTimer placement=new DispatcherTimer { Interval=TimeSpan.FromMilliseconds(500) };
    bool checkingSpace, widgetDay;
    int placementTicks;
    Draw.Rectangle slot, placed;
    IntPtr taskbar;

    [DllImport("user32.dll",CharSet=CharSet.Unicode)]
    static extern IntPtr FindWindow(string name,string title);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)]
    static extern IntPtr FindWindowEx(IntPtr parent,IntPtr start,string name,string title);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr handle);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr handle,out Bounds rect);
    [DllImport("user32.dll")] static extern uint GetDpiForWindow(IntPtr handle);
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h,IntPtr order,int x,int y,int w,int height,uint flags);

    static Draw.Rectangle Area(IntPtr handle) {
        Bounds r;
        if(handle==IntPtr.Zero || !IsWindowVisible(handle) || !GetWindowRect(handle,out r))return Draw.Rectangle.Empty;
        return Draw.Rectangle.FromLTRB(r.left,r.top,r.right,r.bottom);
    }
    static Draw.Rectangle Slot(Draw.Rectangle bar,Draw.Rectangle tray,Draw.Rectangle battery,double scale,int mode=0) {
        if(tray.IsEmpty || !bar.IntersectsWith(tray) || bar.Width<=bar.Height || bar.Height<24*scale)
            return Draw.Rectangle.Empty;
        int right=bar.IntersectsWith(battery)?Math.Min(battery.Left,tray.Left):tray.Left;
        int w=(int)Math.Round(WidgetWidth(mode)*scale),h=Math.Min(bar.Height,(int)Math.Round(40*scale));
        var box=new Draw.Rectangle(right-w-(int)Math.Round(2*scale),bar.Top+(bar.Height-h)/2,w,h);
        return bar.Contains(box)?box:Draw.Rectangle.Empty;
    }
    static bool SpaceAvailable(IntPtr bar,Draw.Rectangle box) {
        // Query Explorer on a worker. Never modify or reparent its windows.
        try {
            var elements=AutomationElement.FromHandle(bar).FindAll(TreeScope.Descendants,
                new OrCondition(new PropertyCondition(AutomationElement.ControlTypeProperty,ControlType.Button),
                                new PropertyCondition(AutomationElement.ControlTypeProperty,ControlType.ListItem)));
            var proposed=new Rect(box.X,box.Y,box.Width,box.Height);
            foreach(AutomationElement el in elements) {
                var r=el.Current.BoundingRectangle;
                if(!r.IsEmpty && r.Width>0 && proposed.IntersectsWith(r))return false;
            }
            return true;
        } catch(ElementNotAvailableException) { return false; }
          catch(COMException) { return false; }
          catch(InvalidOperationException) { return false; }
    }
    [DllImport("user32.dll",CharSet=CharSet.Unicode)]
    static extern int RegisterWindowMessage(string name);
    readonly int taskbarCreated=RegisterWindowMessage("TaskbarCreated");
    static bool DisplayChanged(int msg,IntPtr action) {
        // WM_DISPLAYCHANGE or WM_SETTINGCHANGE / SPI_SETWORKAREA.
        return msg==0x007E || (msg==0x001A && action.ToInt64()==0x002F);
    }
    bool displayPending;
    IntPtr ExplorerMessage(IntPtr hwnd,int msg,IntPtr w,IntPtr l,ref bool handled) {
        if(!disposed && !displayPending && ((msg!=0 && msg==taskbarCreated) || DisplayChanged(msg,w))) {
            displayPending=true;
            win.Dispatcher.BeginInvoke(new Action(()=>{
                displayPending=false;
                if(disposed)return;
                ResetPlacement();
                if(widget!=null)LocateWidget();
            }));
        }
        return IntPtr.Zero;
    }
    void InitWidget() {
        HwndSource.FromHwnd(new WindowInteropHelper(win).EnsureHandle()).AddHook(ExplorerMessage);
        widget=(Window)System.Windows.Markup.XamlReader.Parse(File.ReadAllText(Path.Combine(dir,"Widget.xaml")));
        widget.MouseLeftButtonUp+=delegate { EndHover(); Show(); };
        widget.MouseRightButtonUp+=delegate {
            EndHover();
            icon.ContextMenuStrip.Show(Forms.Cursor.Position,Forms.ToolStripDropDownDirection.AboveLeft);
        };
        var surface=(Border)widget.FindName("HoverLayer");
        widget.MouseEnter+=delegate { surface.Background=ColorOf(widgetDay?"#16000000":"#18FFFFFF"); };
        widget.MouseLeave+=delegate { surface.Background=ColorOf("#01000000"); };
        PaintWidget();
        placement.Tick+=delegate { LocateWidget(); PaintLaunch(false); };
        hover.Start();
        placement.Start();
        LocateWidget();
    }
    string widgetKey;
    static int WidgetWidth(int mode) {return mode==2?244:mode==1?224:74;}
    static bool WidgetLight(int mode) {
        return mode==1 || (mode==0 && Convert.ToInt32(Registry.GetValue(
            @"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize","SystemUsesLightTheme",0))!=0);
    }
    static string ShortEffort(string effort) {
        return effort=="Low"?"L":effort=="Medium"?"M":effort=="High"?"H":effort=="Extra High"?"XH":effort??"?";
    }
    static string WidgetCompareText(Sample d,bool stale) {
        if(stale)return "조회 지연";
        if(d==null)return "측정 대기";
        string actual=String.IsNullOrEmpty(d.requestModel)?"":d.requestModel+" "+ShortEffort(d.requestEffort);
        if(String.IsNullOrEmpty(d.advice))return actual==""?"추천 없음":actual;
        int space=d.advice.IndexOf(' ');
        string target=space<0?d.advice:d.advice.Substring(0,space)+" "+ShortEffort(d.advice.Substring(space+1));
        if(actual=="")return "추천  "+target;
        return actual==target?actual+"  ·  일치":actual+"  →  "+target;
    }
    static string WidgetRemaining(Sample d) {
        if(!Known(d))return "사용량 측정 대기";
        return d.limit.HasValue?"압축까지 약 "+Delta(d.limit,d.used)+" 토큰":"여유 "+Delta(d.window,d.used)+" 토큰";
    }
    static void RenderWidget(Window host,Sample d,int mode,bool day,bool stale,bool showTitle) {
        var surface=(Border)host.FindName("WidgetSurface");
        surface.Width=host.Width=WidgetWidth(mode);
        var r=surface.Resources;
        r["Fill"]=ColorOf(day?"#F1F6FC":"#142339");
        r["TextColor"]=ColorOf(day?"#101521":"#FFFFFF");
        r["Rail"]=ColorOf(day?"#39000000":"#49FFFFFF");
        r["Tone"]=ColorOf(stale?(day?"#984B00":"#FFCA81"):Tint(Level(d),day));
        var label=(TextBlock)host.FindName("WidgetNumber");
        label.Text=Known(d)?Math.Min(100,Math.Floor(Rate(d))).ToString("0")+"%":"—";
        ((Border)host.FindName("WidgetBar")).Width=36*Math.Min(1,Rate(d)/100);
        var details=(Grid)host.FindName("WidgetDetails");
        details.Visibility=mode==0?Visibility.Collapsed:Visibility.Visible;
        details.Width=Math.Max(0,WidgetWidth(mode)-82);
        var title=(TextBlock)host.FindName("WidgetTitle");
        var compare=(TextBlock)host.FindName("WidgetCompare");
        bool named=showTitle && mode!=0 && d!=null && !String.IsNullOrWhiteSpace(d.title);
        title.Text=named?d.title:"";
        title.Visibility=named?Visibility.Visible:Visibility.Collapsed;
        compare.Text=WidgetCompareText(d,stale);
        var left=(TextBlock)host.FindName("WidgetLeft");
        foreach(var line in new[]{compare,left}) {
            bool dense=named && mode==2;
            line.LineStackingStrategy=dense?LineStackingStrategy.BlockLineHeight:LineStackingStrategy.MaxHeight;
            line.LineHeight=dense?13:Double.NaN;
        }
        left.Visibility=mode==2?Visibility.Visible:Visibility.Collapsed;
        left.Text=stale?"마지막 측정값":WidgetRemaining(d);
    }
    int activeWidgetMode;
    void PaintWidget() {
        if(widget==null)return;
        widgetDay=WidgetLight(options.widgetTheme);
        string key=widgetDay+"/"+activeWidgetMode+"/"+IconTitle()+"/"+Level(reading)+"/"+Rate(reading)
            +"/"+WidgetCompareText(reading,delayed) +"/"+WidgetRemaining(reading)+"/"+(options.widgetTitle && reading!=null?reading.title:"");
        if(widgetKey==key)return;
        widgetKey=key;
        RenderWidget(widget,reading,activeWidgetMode,widgetDay,delayed,options.widgetTitle);
        AutomationProperties.SetName(widget,(options.widgetTitle && activeWidgetMode!=0 && reading!=null?reading.title+" · ":"")+IconTitle()+" · "+WidgetCompareText(reading,delayed)+" · "+WidgetRemaining(reading));
    }
    Window widgetPreview;
    bool layoutTitle;
    int layoutMode,layoutTheme,layoutOpacity,layoutDisplay;
    static int MonitorNumber(Forms.Screen screen) {
        string name=screen.DeviceName;
        int i=name.Length,n;
        while(i>0 && Char.IsDigit(name[i-1]))i--;
        return int.TryParse(name.Substring(i),out n) && n>0 && n<=9999?n:0;
    }
    void SetupWidgetOptions() {
        for(int i=0;i<3;i++) {
            int choice=i;
            Click("WidgetMode"+i,()=>{layoutMode=choice;PreviewLayout();});
        }
        Click("WidgetTitleToggle",()=>{layoutTitle=!layoutTitle;PreviewLayout();});
        Click("WidgetTheme",()=>{layoutTheme=(layoutTheme+1)%3;PreviewLayout();});
        Click("WidgetOpacity",()=>{layoutOpacity=layoutOpacity==100?85:layoutOpacity==85?70:100;PreviewLayout();});
        Click("WidgetDisplay",()=>{
            var ids=new System.Collections.Generic.SortedSet<int>();
            foreach(var screen in Forms.Screen.AllScreens)ids.Add(MonitorNumber(screen));
            int next=0;
            foreach(int id in ids)if(id>layoutDisplay){next=id;break;}
            layoutDisplay=next;PreviewLayout();
        });
    }
    void LoadWidgetOptions(Preferences o) {
        layoutTitle=o.widgetTitle;layoutMode=o.widgetMode;layoutTheme=o.widgetTheme;
        layoutOpacity=o.widgetOpacity;layoutDisplay=o.widgetDisplay;
        PreviewLayout();
    }
    void StoreWidgetOptions(Preferences o) {
        o.widgetTitle=layoutTitle;o.widgetMode=layoutMode;o.widgetTheme=layoutTheme;
        o.widgetOpacity=layoutOpacity;o.widgetDisplay=layoutDisplay;
    }
    void PreviewLayout() {
        for(int i=0;i<3;i++) {
            var b=Get<Button>("WidgetMode"+i);
            b.SetResourceReference(Control.BackgroundProperty,layoutMode==i?"Accent":"Card");
            b.SetResourceReference(Control.ForegroundProperty,layoutMode==i?"SelectedInk":"Ink");
        }
        Get<Button>("WidgetTitleToggle").Content=layoutTitle?"켜짐":"꺼짐";
        Get<Button>("WidgetTheme").Content=new[]{"Windows","라이트","다크"}[layoutTheme];
        Get<Button>("WidgetOpacity").Content=layoutOpacity+"%";
        Get<Button>("WidgetDisplay").Content=layoutDisplay==0?"주 모니터":"디스플레이 "+layoutDisplay;
        if(widgetPreview==null) {
            widgetPreview=(Window)System.Windows.Markup.XamlReader.Parse(File.ReadAllText(Path.Combine(dir,"Widget.xaml")));
            var child=(Border)widgetPreview.Content;
            widgetPreview.Content=null;
            Get<ContentControl>("WidgetPreview").Content=child;
        }
        RenderWidget(widgetPreview,new Sample {used=151164,window=258400,limit=244800,requestModel="Astra",
            requestEffort="Medium",title="작업표시줄 위젯 검증",advice="Sol Low"},layoutMode,WidgetLight(layoutTheme),false,layoutTitle);
        Get<ContentControl>("WidgetPreview").Opacity=layoutOpacity/100.0;
    }
    bool OverWidget(Draw.Point point) {
        var hwnd=new WindowInteropHelper(widget).Handle;
        if(!Area(hwnd).Contains(point))return false;
        var top=GetAncestor(WindowFromPoint(point),2);
        // Explorer can raise the taskbar on pointer entry. Only restore our
        // position above Explorer, never above another app or a flyout.
        if(top==taskbar && !icon.ContextMenuStrip.Visible)
            SetWindowPos(hwnd,new IntPtr(-1),0,0,0,0,0x0013);
        return GetAncestor(WindowFromPoint(point),2)==hwnd;
    }
    void Fallback() {
        placed=Draw.Rectangle.Empty;
        placementTicks=1;
        if(widget.IsVisible)widget.Hide();
        if(!icon.Visible)icon.Visible=true;
    }
    int placementRevision;
    void ResetPlacement() {
        placementRevision++;
        slot=placed=Draw.Rectangle.Empty;
        taskbar=IntPtr.Zero;
        placementTicks=0;
        widgetKey=null;
        if(widget!=null && widget.IsVisible)widget.Hide();
        icon.Visible=false;
        icon.Visible=true;
        PaintWidget();
    }
    IntPtr WidgetTaskbar() {
        var main=FindWindow("Shell_TrayWnd",null);
        if(options.widgetDisplay==0)return main;
        foreach(var screen in Forms.Screen.AllScreens) {
            if(MonitorNumber(screen)!=options.widgetDisplay)continue;
            if(screen.Primary)return main;
            IntPtr h=IntPtr.Zero;
            while((h=FindWindowEx(IntPtr.Zero,h,"Shell_SecondaryTrayWnd",null))!=IntPtr.Zero)
                if(screen.Bounds.IntersectsWith(Area(h)))return h;
            return IntPtr.Zero;
        }
        return main;
    }
    static double BarScale(IntPtr bar) {
        try { return Math.Max(1,GetDpiForWindow(bar)/96.0); }
        catch(EntryPointNotFoundException) { return 1; }
    }
    static bool PlacementMatches(Draw.Rectangle expected,Draw.Rectangle actual) {
        // Fallback to the notification icon has no window to reposition.
        return expected.IsEmpty || expected==actual;
    }
    void LocateWidget() {
        if(!options.widget){slot=Draw.Rectangle.Empty; Fallback(); return;}
        var bar=WidgetTaskbar();
        if(taskbar!=IntPtr.Zero && bar!=taskbar)ResetPlacement();
        var area=Area(bar);
        if(area.IsEmpty){ slot=Draw.Rectangle.Empty; Fallback(); return; }
        var tray=Area(FindWindowEx(bar,IntPtr.Zero,"TrayNotifyWnd",null));
        var battery=Area(FindWindowEx(bar,IntPtr.Zero,"WirelessBatteryWidget",null));
        double scale=BarScale(bar);
        // Reserve the clock and status area on secondary taskbars without TrayNotifyWnd.
        if(tray.IsEmpty && bar!=FindWindow("Shell_TrayWnd",null)) {
            int reserved=(int)Math.Ceiling(160*scale);
            tray=new Draw.Rectangle(area.Right-reserved,area.Top,reserved,area.Height);
        }
        var compact=Slot(area,tray,battery,scale);
        int mode=options.widgetMode;
        var candidate=Slot(area,tray,battery,scale,mode);
        if(candidate.IsEmpty || (mode==2 && area.Height<36*scale)){candidate=compact;mode=0;}
        if(candidate.IsEmpty || !Forms.Screen.FromRectangle(area).Bounds.Contains(candidate)) {
            slot=Draw.Rectangle.Empty; Fallback(); return;
        }
        // Avoid drawing above full-screen applications or a hidden taskbar.
        var probe=new Draw.Point(candidate.Right+1,candidate.Top+candidate.Height/2);
        if(GetAncestor(WindowFromPoint(probe),2)!=bar && !icon.ContextMenuStrip.Visible && !mini.IsVisible) {
            if(widget.IsVisible)widget.Hide();
            placementTicks=0;
            return;
        }
        // A display can disappear while UI Automation is checking free space.
        // Do not commit the old coordinates or leave a stale widget floating.
        if(!slot.IsEmpty && candidate!=slot) {
            // Showing the fallback icon here could resize the tray again.
            slot=placed=Draw.Rectangle.Empty;
            if(widget.IsVisible)widget.Hide();
        }
        if(checkingSpace || icon.ContextMenuStrip.Visible)return;
        if(candidate==slot && taskbar==bar && placementTicks-- > 0 &&
           PlacementMatches(placed,Area(new WindowInteropHelper(widget).Handle)))return;
        slot=candidate; taskbar=bar; placementTicks=0;
        int revision=placementRevision;
        checkingSpace=true;
        Task.Run(()=>SpaceAvailable(bar,candidate)?mode:
            mode!=0 && !compact.IsEmpty && SpaceAvailable(bar,compact)?0:-1).ContinueWith(t=>{
            int fit=t.Status==TaskStatus.RanToCompletion?t.Result:-1;
            if(disposed)return;
            win.Dispatcher.BeginInvoke(new Action(()=>{
                checkingSpace=false;
                if(disposed || !options.widget)return;
                if(revision!=placementRevision || slot!=candidate || Area(bar)!=area ||
                   WidgetTaskbar()!=bar || BarScale(bar)!=scale) {
                    LocateWidget();
                    return;
                }
                if(fit<0) { Fallback(); return; }
                var actual=fit==0?compact:candidate;
                activeWidgetMode=fit;
                PaintWidget();
                if(GetAncestor(WindowFromPoint(probe),2)!=bar || icon.ContextMenuStrip.Visible)return;
                var hwnd=new WindowInteropHelper(widget).EnsureHandle();
                if(!widget.IsVisible) {
                    widget.Opacity=0;
                    widget.Show();
                }
                var center=new Draw.Point(actual.X+actual.Width/2,actual.Y+actual.Height/2);
                bool covered=GetAncestor(WindowFromPoint(center),2)==bar;
                if((covered || Area(hwnd)!=actual) &&
                   !SetWindowPos(hwnd,new IntPtr(-1),actual.X,actual.Y,actual.Width,actual.Height,0x0010)) {
                    Fallback(); return;
                }
                widget.Opacity=options.widgetOpacity/100.0;
                // Recheck a compact fallback after one second. A successful
                // placement still gets the normal five-second overlap check.
                placed=actual;
                placementTicks=fit==options.widgetMode?9:1;
                if(icon.Visible && alertIcon!=icon)icon.Visible=false;
            }));
        });
    }
 }
}
