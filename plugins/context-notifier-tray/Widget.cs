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
    Draw.Rectangle slot;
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
    static Draw.Rectangle Slot(Draw.Rectangle bar,Draw.Rectangle tray,Draw.Rectangle battery,double scale) {
        if(tray.IsEmpty || !bar.IntersectsWith(tray) || bar.Width<=bar.Height || bar.Height<24*scale)
            return Draw.Rectangle.Empty;
        int right=bar.IntersectsWith(battery)?Math.Min(battery.Left,tray.Left):tray.Left;
        int w=(int)Math.Round(74*scale),h=Math.Min(bar.Height,(int)Math.Round(40*scale));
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
    IntPtr ExplorerMessage(IntPtr hwnd,int msg,IntPtr w,IntPtr l,ref bool handled) {
        if(!disposed && msg!=0 && msg==taskbarCreated) {
            win.Dispatcher.BeginInvoke(new Action(()=>{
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
        var surface=(Border)widget.FindName("WidgetSurface");
        widget.MouseEnter+=delegate { surface.Background=ColorOf(widgetDay?"#16000000":"#18FFFFFF"); };
        widget.MouseLeave+=delegate { surface.Background=ColorOf("#01000000"); };
        PaintWidget();
        placement.Tick+=delegate { LocateWidget(); PaintLaunch(false); };
        hover.Start();
        placement.Start();
        LocateWidget();
    }
    string widgetKey;
    void PaintWidget() {
        if(widget==null)return;
        widgetDay=Convert.ToInt32(Registry.GetValue(
            @"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize","SystemUsesLightTheme",0))!=0;
        string key=widgetDay+"/"+IconTitle()+"/"+Level(reading)+"/"+Rate(reading);
        if(widgetKey==key)return;
        widgetKey=key;
        var r=widget.Resources;
        r["TextColor"]=ColorOf(widgetDay?"#101521":"#FFFFFF");
        r["Rail"]=ColorOf(widgetDay?"#39000000":"#49FFFFFF");
        r["Tone"]=ColorOf(delayed?(widgetDay?"#984B00":"#FFCA81"):Tint(Level(reading),widgetDay));
        var label=(TextBlock)widget.FindName("WidgetNumber");
        label.Text=Known(reading)?Math.Min(100,Math.Floor(Rate(reading))).ToString("0")+"%":"—";
        ((Border)widget.FindName("WidgetBar")).Width=36*Math.Min(1,Rate(reading)/100);
        AutomationProperties.SetName(widget,IconTitle());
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
        if(widget.IsVisible)widget.Hide();
        if(!icon.Visible)icon.Visible=true;
    }
    int placementRevision;
    void ResetPlacement() {
        placementRevision++;
        slot=Draw.Rectangle.Empty;
        taskbar=IntPtr.Zero;
        placementTicks=0;
        widgetKey=null;
        if(widget!=null && widget.IsVisible)widget.Hide();
        icon.Visible=false;
        icon.Visible=true;
        PaintWidget();
    }
    void LocateWidget() {
        if(!options.widget){slot=Draw.Rectangle.Empty; Fallback(); return;}
        var bar=FindWindow("Shell_TrayWnd",null);
        if(taskbar!=IntPtr.Zero && bar!=taskbar)ResetPlacement();
        var area=Area(bar);
        if(area.IsEmpty){ slot=Draw.Rectangle.Empty; Fallback(); return; }
        var tray=Area(FindWindowEx(bar,IntPtr.Zero,"TrayNotifyWnd",null));
        var battery=Area(FindWindowEx(bar,IntPtr.Zero,"WirelessBatteryWidget",null));
        double scale=1;
        try { scale=Math.Max(1,GetDpiForWindow(bar)/96.0); } catch(EntryPointNotFoundException) {}
        var candidate=Slot(area,tray,battery,scale);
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
        if(checkingSpace || icon.ContextMenuStrip.Visible)return;
        if(candidate==slot && taskbar==bar && placementTicks-- > 0)return;
        slot=candidate; taskbar=bar; placementTicks=9;
        int revision=placementRevision;
        checkingSpace=true;
        Task.Run(()=>SpaceAvailable(bar,candidate)).ContinueWith(t=>{
            bool free=t.Status==TaskStatus.RanToCompletion && t.Result;
            if(disposed)return;
            win.Dispatcher.BeginInvoke(new Action(()=>{
                checkingSpace=false;
                if(disposed || revision!=placementRevision || !options.widget || slot!=candidate || Area(bar)!=area)return;
                if(!free) { Fallback(); return; }
                if(GetAncestor(WindowFromPoint(probe),2)!=bar || icon.ContextMenuStrip.Visible)return;
                var hwnd=new WindowInteropHelper(widget).EnsureHandle();
                if(!widget.IsVisible) {
                    widget.Opacity=0;
                    widget.Show();
                }
                var center=new Draw.Point(slot.X+slot.Width/2,slot.Y+slot.Height/2);
                bool covered=GetAncestor(WindowFromPoint(center),2)==bar;
                if((covered || Area(hwnd)!=slot) &&
                   !SetWindowPos(hwnd,new IntPtr(-1),slot.X,slot.Y,slot.Width,slot.Height,0x0010)) {
                    Fallback(); return;
                }
                widget.Opacity=1;
                if(icon.Visible && alertIcon!=icon)icon.Visible=false;
            }));
        });
    }
 }
}
