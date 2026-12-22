using System;
using System.IO;
using System.Diagnostics;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Threading;
namespace ContextNotifier {
 public static class Tests {
    [STAThread]
    public static int Main(string[] args) {
        try { Tray.Check(args[0],args[1],args[2],args[3]); return 0; }
        catch(Exception error) { Console.WriteLine(error);return 1; }
    }
 }
}
namespace ContextNotifier {
 public partial class Tray {
    void Pump(int waitMs=300) {
        var frame = new DispatcherFrame();
        var clock = Stopwatch.StartNew();
        var tick = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(40) };
        tick.Tick += delegate { if ((!updating && clock.ElapsedMilliseconds>waitMs) || clock.ElapsedMilliseconds>12000) frame.Continue=false; };
        tick.Start();
        Dispatcher.PushFrame(frame);
        tick.Stop();
        if (updating) throw new Exception("Timeout");
        win.UpdateLayout();
    }
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern IntPtr GetWindowDpiAwarenessContext(IntPtr hwnd);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern bool AreDpiAwarenessContextsEqual(IntPtr a, IntPtr b);
    void CheckDpi() {
        var hwnd=new System.Windows.Interop.WindowInteropHelper(win).Handle;
        if(!AreDpiAwarenessContextsEqual(GetWindowDpiAwarenessContext(hwnd), new IntPtr(-4)))
            throw new Exception("Expected PerMonitorV2");
        var actual=VisualTreeHelper.GetDpi(win);
        foreach(var scale in new[]{1.0,1.25,1.5,1.0}) {
            SetTextDpi(new DpiScale(scale,scale));
            foreach(var text in new[]{Get<TextBlock>("TitleText"),Get<TextBlock>("Updated"),metrics[0]})
                CheckCache(text,scale);
        }
        SetTextDpi(actual);
        Console.WriteLine("PerMonitorV2, DPI {0}, text policy 100/125/150/100 passed",actual.PixelsPerInchX);
    }
    static void CheckCache(TextBlock text) {
        CheckCache(text,VisualTreeHelper.GetDpi(text).DpiScaleX);
    }
    static void CheckCache(TextBlock text,double scale) {
        if(scale%1!=0) {
            if(text.CacheMode!=null) throw new Exception("Resampled fractional text: "+text.Name);
            return;
        }
        var cache=text.CacheMode as BitmapCache;
        if(cache==null || cache.RenderAtScale!=2 || cache.EnableClearType || !cache.SnapsToDevicePixels ||
            RenderOptions.GetBitmapScalingMode(text)!=BitmapScalingMode.HighQuality)
            throw new Exception("Unexpected glyph cache: "+text.Name);
    }
    void Capture(string dir, string key) {
        Pump();
        var frame=Get<Border>("SurfaceFrame");
        if(modern && (frame.CornerRadius!=new CornerRadius(0) ||
            frame.BorderThickness!=new Thickness(0) || frame.Padding!=new Thickness(1)))
            throw new Exception("Duplicate frame or changed inset");
        if(!modern && (frame.CornerRadius!=new CornerRadius(16) || frame.BorderThickness!=new Thickness(1)))
            throw new Exception("Missing fallback frame");
        var body = Get<TextBlock>("TitleText");
        Console.WriteLine("{0}: {1} {2} {3} {4} {5}",key,body.FontSize,body.FontWeight,
            TextOptions.GetTextFormattingMode(body), TextOptions.GetTextRenderingMode(body), TextOptions.GetTextHintingMode(body));
        if(body.FontSize!=14 || body.FontWeight!=FontWeights.Medium ||
           TextOptions.GetTextFormattingMode(body)!=TextFormattingMode.Ideal ||
           TextOptions.GetTextRenderingMode(body)!=TextRenderingMode.Grayscale ||
           TextOptions.GetTextHintingMode(body)!=TextHintingMode.Fixed)
            throw new Exception("Unexpected popup typography");
        foreach(var name in new[]{"Updated","Compacted","Health","Range"})
            if(Get<TextBlock>(name).FontSize!=13)throw new Exception("Small text: "+name);
        foreach(var name in new[]{"TitleText","Updated","Compacted","Health","Range","Percent","Size","LeftCount"})
            CheckCache(Get<TextBlock>(name));
        if(Get<TextBlock>("Chevron").CacheMode!=null)throw new Exception("Icon cached as text");
        if(key!="settings") {
            foreach(var value in metrics) {
                if(!value.IsVisible)continue;
                CheckCache(value);
                var row=(Grid)value.Parent;
                if(row.Children[0].DesiredSize.Width+value.DesiredSize.Width>row.ActualWidth)
                    throw new Exception("Overlapping metric");
            }
        }
        if (String.IsNullOrEmpty(dir)) return;
        var dpi=VisualTreeHelper.GetDpi(win);
        var image = new System.Windows.Media.Imaging.RenderTargetBitmap(
            (int)Math.Ceiling(win.ActualWidth*dpi.DpiScaleX),(int)Math.Ceiling(win.ActualHeight*dpi.DpiScaleY),
            dpi.PixelsPerInchX,dpi.PixelsPerInchY,PixelFormats.Pbgra32);
        image.Render((Visual)win.Content);
        var encoder = new System.Windows.Media.Imaging.PngBitmapEncoder();
        encoder.Frames.Add(System.Windows.Media.Imaging.BitmapFrame.Create(image));
        using(var output=File.Create(Path.Combine(dir,key+".png"))) encoder.Save(output);
    }
    void CheckMonitors() {
        options.widget=true;
        options.widgetOpacity=100;
        options.widgetTitle=true;
        background.Stop();
        UpdateMeter(new Sample {title="위젯 표시 검증",used=72810,window=258400,limit=244800,
            requestModel="Astra",requestEffort="Medium",advice="Astra Medium"});
        InitWidget();
        int count=0;
        foreach(var screen in System.Windows.Forms.Screen.AllScreens) {
            int number=MonitorNumber(screen);
            if(number<=0)throw new Exception("Display number");
            for(int mode=0;mode<3;mode++) {
                options.widgetDisplay=number;
                options.widgetMode=mode;
                ResetPlacement();
                for(int i=0;i<12;i++) {
                    LocateWidget();Pump(250);
                    if(widget.IsVisible && widget.Opacity>0 && !checkingSpace)break;
                }
                Pump(400);
                var hwnd=new System.Windows.Interop.WindowInteropHelper(widget).Handle;
                var box=Area(hwnd);
                var bar=Area(WidgetTaskbar());
                var point=new System.Drawing.Point(box.Left+box.Width/2,box.Top+box.Height/2);
                bool hit=hwnd!=IntPtr.Zero && GetAncestor(WindowFromPoint(point),2)==hwnd;
                Console.WriteLine("Display {0} mode {1} actual {2} bar {3} box {4} hit {5} visible {6} dpi {7}",
                    number,mode,activeWidgetMode,bar,box,hit,widget.IsVisible,GetDpiForWindow(WidgetTaskbar()));
                var title=(TextBlock)widget.FindName("WidgetTitle");
                if(title.IsVisible!=(mode!=0) || (mode!=0 && title.Text!="위젯 표시 검증"))
                    throw new Exception("Physical widget title");
                if(!hit || !widget.IsVisible || widget.Opacity<=0 || !screen.Bounds.Contains(box) ||
                   !bar.Contains(box) || mode!=activeWidgetMode || box.Width!=(int)Math.Round(WidgetWidth(mode)*GetDpiForWindow(WidgetTaskbar())/96.0))
                    throw new Exception("Physical widget placement");
            }
            count++;
        }
        if(count<2)throw new Exception("Two monitors required");
        int original=options.widgetDisplay;
        foreach(int target in new[]{9999,original}) {
            options.widgetDisplay=target;
            int before=placementRevision;
            bool handled=false;
            ExplorerMessage(IntPtr.Zero,0x007E,IntPtr.Zero,IntPtr.Zero,ref handled);
            ExplorerMessage(IntPtr.Zero,0x001A,new IntPtr(0x002F),IntPtr.Zero,ref handled);
            for(int i=0;i<16;i++) {
                Pump(250);
                if(!displayPending && !checkingSpace && widget.IsVisible && widget.Opacity>0)break;
            }
            var hwnd=new System.Windows.Interop.WindowInteropHelper(widget).Handle;
            if(placementRevision<=before || !widget.IsVisible || widget.Opacity<=0 ||
               !Area(WidgetTaskbar()).Contains(Area(hwnd)) ||
               (target==9999 && WidgetTaskbar()!=FindWindow("Shell_TrayWnd",null)))
                throw new Exception("Display loss/return simulation");
        }
        Console.WriteLine("Display loss and return notifications passed");
        Console.WriteLine("Physical display checks passed");
    }
    void CheckWidget() {
        var bar=new System.Drawing.Rectangle(0,1392,3440,48);
        var tray=new System.Drawing.Rectangle(2818,1392,622,48);
        var battery=new System.Drawing.Rectangle(2742,1392,74,48);
        var empty=System.Drawing.Rectangle.Empty;
        var box=Slot(bar,tray,battery,1);
        if(box.Right!=2740 || box.Width!=74 || box.Height!=40 || !bar.Contains(box))
            throw new Exception("Battery anchor");
        if(Slot(bar,tray,empty,1).Right!=2816 || !Slot(bar,empty,empty,1).IsEmpty ||
           !Slot(bar,tray,new System.Drawing.Rectangle(15,1392,74,48),1).IsEmpty)
            throw new Exception("Widget fallback");
        if(Slot(bar,tray,battery,1.5).Width!=111)throw new Exception("Widget scaling");
        if(!DisplayChanged(0x007E,IntPtr.Zero) || !DisplayChanged(0x001A,new IntPtr(0x002F)) ||
           DisplayChanged(0x001A,IntPtr.Zero) || DisplayChanged(0x000F,IntPtr.Zero))
            throw new Exception("Display notification filtering");
        if(PlacementMatches(box,empty) || !PlacementMatches(box,box) ||
           !PlacementMatches(empty,empty) || PlacementMatches(box,Slot(bar,tray,battery,1.5)))
            throw new Exception("Display geometry invalidation");
        foreach(double dpi in new[]{1.0,1.25,1.5,2.0}) {
            var left=new System.Drawing.Rectangle(-2560,-48,2560,48);
            var end=new System.Drawing.Rectangle(-248,-48,248,48);
            for(int mode=0;mode<3;mode++) {
                var check=Slot(left,end,empty,dpi,mode);
                if(!left.Contains(check) || check.Right>end.Left || check.Width!=(int)Math.Round(WidgetWidth(mode)*dpi))
                    throw new Exception("Secondary placement");
                var primary=Slot(bar,tray,battery,1,mode);
                if(PlacementMatches(check,primary) || PlacementMatches(primary,check))
                    throw new Exception("Monitor loss and return");
            }
        }
        if(WidgetCompareText(null,false)!="측정 대기" || WidgetCompareText(null,true)!="조회 지연" ||
            WidgetRemaining(new Sample {used=45000,window=100000,limit=40000})!="압축까지 약 0 토큰")
            throw new Exception("Widget missing/limit");
        Console.WriteLine("Widget placement, fallback and scaling passed");
    }
    void CheckWidgetAlerts() {
        FinishAlert(false);
        options.widget=true;
        options.widgetOpacity=100; options.widgetMode=0; options.widgetDisplay=0;
        InitWidget();
        Pump(2400);
        if(!widget.IsVisible || icon.Visible || widget.Opacity!=1)
            throw new Exception("Expected a visible taskbar widget and hidden meter icon");
        long now=DateTimeOffset.UtcNow.ToUnixTimeSeconds();
        alerts.started=now-5;
        var sample=new Sample {sid="widget-test",adviceStamp=now,requestModel="Astra",requestEffort="Medium",
            advice="Astra High",adviceDetail="위젯 알림 테스트",adviceConfidence="보통",adviceComparison="추론 높이기"};
        NotifyAdvice(sample);
        if(alertIcon==null || alertIcon==icon || !alertIcon.Visible || !alertExpiry.IsEnabled ||
           Object.ReferenceEquals(alertIcon.Icon,icon.Icon))throw new Exception("Independent registration");
        var sender=alertIcon;
        NotifyAdvice(sample);
        if(alertIcon!=sender)throw new Exception("Duplicate delivery");
        Pump(4500);
        Console.WriteLine("Widget visible={0}, meter visible={1}, shown={2}",widget.IsVisible,icon.Visible,alertShown);
        string history=File.ReadAllText(logPath);
        if(!alertShown || !history.Contains("더 높은 설정 추천 · 전송 요청 완료") ||
           !history.Contains("알림 전용") || !history.Contains("더 높은 설정 추천 · Windows 표시 신호 수신"))
            throw new Exception("No widget balloon callback");
        OnAlertClosed(sender,EventArgs.Empty);
        if(alertIcon!=null || alertExpiry.IsEnabled || icon.Visible || !widget.IsVisible)
            throw new Exception("Widget alert cleanup");
        Console.WriteLine("Widget delivery, deduplication, display signal and cleanup passed");
    }
    void CheckRecovery() {
        var saved=current;
        ResolveReading(new Reply {current=saved,screenSamples=3,screenFallbacks=1,screenLatency="접근성 조회 최근 3회",screenMissSummary="제목 중복 1회"});
        if(!screenHealth.Contains("접근성 조회 최근 3회") || !screenHealth.Contains("창 미확인 사유  제목 중복 1회"))throw new Exception("Screen diagnostics");
        ResolveReading(new Reply {current=saved,screenSamples=1});
        if(screenHealth.Contains("접근성 조회") || screenHealth.Contains("창 미확인 사유"))throw new Exception("Stale screen diagnostics");
        var failure=new Reply { error="test", failure="busy" };
        Present(ResolveReading(failure));
        if(!delayed || current!=saved || Get<TextBlock>("Health").Text!="조회 지연" ||
           !IconTitle().Contains("조회 지연") || !Get<Button>("Settings").IsEnabled)
            throw new Exception("Missing delayed status");
        if(failures!=1 || !Get<TextBlock>("Health").ToolTip.ToString().Contains("DB 사용 중"))
            throw new Exception("Missing error reason");
        PaintMini();
        if(Label("Badge").Text!="조회 지연")throw new Exception("Mini delayed");
        selected="different";
        if(ResolveReading(failure)!=null)throw new Exception("Stale selection");
        selected=null;
        lastSuccess=DateTime.UtcNow.AddMinutes(-3);
        if(ResolveReading(failure)!=null)throw new Exception("Stale timeout");
        if(ResolveReading(new Reply { missing=true })!=null || delayed)throw new Exception("Missing selection");
        Present(ResolveReading(new Reply {current=saved}));
        if(failures!=0 || delayed || !Get<Button>("Settings").IsEnabled || IconTitle().Contains("조회 지연"))
            throw new Exception("Recovery");
        Console.WriteLine("Delayed / expiry / selection isolation / recovery passed");
    }
    void CheckMeter() {
        if(iconKey!="0/58" || !background.IsEnabled)throw new Exception("Live icon");
        var history=Ask(current.sid,true);
        if(history.points==null || history.points.Length!=97)throw new Exception("24 hour history");
        Console.WriteLine("Meter {0}, samples {1}",iconKey,history.points.Length);
        hover.Stop();
        hoverPoint=System.Windows.Forms.Cursor.Position;
        ShowMini(); Pump();
        for(int i=0;graphBusy && i<24;i++)Pump();
        foreach(var name in new[]{"Chat","Rate","Tokens","Remaining","Peak","Hint","Badge"}) {
            var text=Label(name);
            CheckCache(text);
            if(text.FontSize!=(name=="Rate"?32:name=="Chat"?14:13))
                throw new Exception("Mini font size changed");
            for(DependencyObject node=text;node!=null;node=VisualTreeHelper.GetParent(node))
                if(node is UIElement && ((UIElement)node).Effect!=null)
                    throw new Exception("Effect on mini text layer");
        }
        if(!mini.IsVisible || Label("Rate").Text!="58.5%" || Label("Peak").Text=="")
            throw new Exception("Hover chart");
        EndHover();
        if(mini.IsVisible || !win.IsVisible)throw new Exception("Mini dismissal");
        DrawGraph();
        if(((Canvas)mini.FindName("Chart")).Children.Count!=0)throw new Exception("Hidden graph retained");
        if(PollSeconds(false,false,true)!=1 || PollSeconds(true,false,true)!=3 ||
           PollSeconds(false,true,true)!=2 || PollSeconds(true,true,true)!=5 ||
           PollSeconds(false,false,false)!=5)throw new Exception("Eco cadence");
    }
    void CheckAnalysis(string export) {
        Press("Analyze"); Pump();
        for(int i=0;graphBusy && i<24;i++)Pump();
        if(report==null)throw new Exception("No analysis");
        if(report.graphs!=null) {
            if(report.entries.Length!=1 || report.entries[0].before!=182630 || report.entries[0].after!=99000 ||
               !report.minutes.HasValue || !report.turns.HasValue || !report.spike.HasValue)
                throw new Exception("Forecast, spike or compaction missing "+Estimate());
            foreach(var panel in new[]{win,mini}) {
                if(panel==mini)ShowMini();
                var buttons=(System.Windows.Controls.Primitives.UniformGrid)panel.FindName("Periods");
                foreach(int k in new[]{0,1,3,2}) {
                    ((Button)buttons.Children[k]).RaiseEvent(new RoutedEventArgs(Button.ClickEvent)); Pump(60);
                    if(period!=k || points.Length!=report.graphs[k].Length ||
                        ((TextBlock)panel.FindName("StartAxis")).Text!=periods[k]+" 전")throw new Exception("Period");
                }
                if(panel==mini) {
                    foreach(string mode in new[]{"dark","light"}) {
                    theme=mode; PaintMini(); Pump(100);
                    var dpi=VisualTreeHelper.GetDpi(mini);
                    var image=new System.Windows.Media.Imaging.RenderTargetBitmap(
                        (int)Math.Ceiling(mini.ActualWidth*dpi.DpiScaleX),(int)Math.Ceiling(mini.ActualHeight*dpi.DpiScaleY),
                        dpi.PixelsPerInchX,dpi.PixelsPerInchY,PixelFormats.Pbgra32);
                    image.Render((Visual)mini.Content);
                    var encoder=new System.Windows.Media.Imaging.PngBitmapEncoder();
                    encoder.Frames.Add(System.Windows.Media.Imaging.BitmapFrame.Create(image));
                    using(var output=File.Create(Path.Combine(export,"mini-"+mode+".png")))encoder.Save(output);
                    }
                    theme="dark";
                    EndHover();
                }
            }
            Console.WriteLine("Four periods, forecast, spike, history passed: "+Estimate());
            if(!report.averageGrowth.HasValue || !report.remaining.HasValue || !CanHandoff() ||
               !Get<TextBlock>("ForecastDetail").Text.Contains("예측 신뢰도"))
                throw new Exception("Runway missing: "+Get<TextBlock>("ForecastDetail").Text);
            Capture(export,"analysis");
            bool suggested=report.prepareHandoff;
            report.prepareHandoff=true; DrawRunway();
            if(!Get<TextBlock>("HandoffHint").IsVisible)throw new Exception("Handoff prompt missing");
            delayed=true; DrawRunway();
            if(Get<Button>("OpenHandoff").IsVisible || Get<TextBlock>("HandoffHint").IsVisible)
                throw new Exception("Stale actions");
            delayed=false; report.prepareHandoff=suggested; DrawRunway();
            string sourceChat=current.sid;
            Press("OpenHandoff"); Pump();
            if(!Editing || chatView!="Notes" || noteScope!="chat" || chatList==null || current.sid!=sourceChat)
                throw new Exception("Handoff navigation "+Get<TextBlock>("ListInfo").Text);
            Press("Cancel"); Pump();
        } else if(!Estimate().Contains("0.9.0"))throw new Exception("Legacy fallback");
        Press("Analyze"); Pump();
    }
    void CheckMotion() {
        var saved=current;
        var fill=Get<Border>("Fill");
        var percent=Get<TextBlock>("Percent");
        var track=Get<Border>("Track");
        var high=new Sample {sid=saved.sid,used=90000,window=100000,warning=85000};
        var low=new Sample {sid=saved.sid,used=10000,window=100000,warning=85000};
        foreach(var next in new[]{high,low}) {
            double from=fill.Width;
            double start=(double)percent.GetValue(PercentValue);
            double target=next.used.Value/1000.0;
            double end=target*track.ActualWidth/100;
            var prior=((SolidColorBrush)Get<TextBlock>("Health").Foreground).Color;
            Present(next);
            Pump(95);
            var tint=(SolidColorBrush)Get<TextBlock>("Health").Foreground;
            var midColor=tint.Color;
            double mid=(double)percent.GetValue(PercentValue);
            Console.WriteLine("Motion {0}: {1:F1} -> {2:F1} -> {3}; bar {4:F1}",Motion,start,mid,target,fill.Width);
            if(Motion && ((mid-start)*(mid-target)>=0 || (fill.Width-from)*(fill.Width-end)>=0))
                throw new Exception("Missing intermediate usage");
            Pump(500);
            if(Motion && (midColor==prior || midColor==tint.Color))
                throw new Exception("Status color did not transition");
            if(Math.Abs(fill.Width-end)>.01 || (double)percent.GetValue(PercentValue)!=target)
                throw new Exception("Incorrect final usage");
        }
        Present(low);
        if(DependencyPropertyHelper.GetValueSource(fill,FrameworkElement.WidthProperty).IsAnimated)
            throw new Exception("Unchanged usage restarted motion");
        Present(saved);
        Pump(520);
        theme=light?"dark":"light";
        ApplyTheme();
        var ink=(SolidColorBrush)win.Resources["Ink"];
        Pump(70);
        var middle=ink.Color;
        Pump();
        if(Motion && middle==ink.Color)throw new Exception("Theme did not transition");
        timer.Start();
        Hide(); Show(); Pump();
        if(!win.IsVisible || closing || !timer.IsEnabled)throw new Exception("Reopen during close");
    }
    void CheckPicker() {
        var clip=Get<Border>("Picker");
        var arrow=(RotateTransform)Get<TextBlock>("PickerChevron").RenderTransform;
        Pump();
        double closed=win.ActualHeight;
        for(int pass=0;pass<2;pass++) {
            int frames=0;
            double expanded=win.ActualHeight;
            double height=0,angle=0,alpha=0;
            EventHandler sample=delegate {
                if(arrow.Angle>0 && arrow.Angle<180 && clip.Opacity>0 && clip.Opacity<1 &&
                   win.ActualHeight>closed && (pass==0 || win.ActualHeight<expanded)) {
                    frames++;
                    if(height==0 || Math.Abs(clip.Opacity-.5)<Math.Abs(alpha-.5)) {
                        height=win.ActualHeight;
                        angle=arrow.Angle;
                        alpha=clip.Opacity;
                    }
                }
            };
            CompositionTarget.Rendering+=sample;
            try { Press("SelectChat"); Pump(); }
            finally { CompositionTarget.Rendering-=sample; }
            Console.WriteLine("Picker {0}: {1} intermediate frames, height {2}, angle {3:F1}, opacity {4:F2}",
                pass==0?"open":"close",frames,height,angle,alpha);
            if(Motion && (frames==0 || (pass==0 && height>=win.ActualHeight)))throw new Exception("No picker animation frames");
            if(pass==0 && (!pickerOpen || win.ActualHeight<=closed || arrow.Angle!=180 || clip.Opacity!=1))
                throw new Exception("Picker did not open");
            if(pass==1 && (pickerOpen || clip.IsVisible || win.ActualHeight!=closed || arrow.Angle!=0))
                throw new Exception("Picker did not close");
        }
        Press("SelectChat"); Pump(35); Press("SelectChat"); Press("SelectChat"); Press("SelectChat"); Pump();
        // A delayed layout pass may follow Completed under load. Still require every final state.
        for(int i=0;i<8 && !pickerOpen && (clip.IsVisible || win.ActualHeight!=closed || arrow.Angle!=0);i++)Pump(50);
        if(pickerOpen || clip.IsVisible || win.ActualHeight!=closed || arrow.Angle!=0)
            throw new Exception(String.Format("Interrupted picker: open={0} visible={1} height={2}/{3} angle={4}",pickerOpen,clip.IsVisible,win.ActualHeight,closed,arrow.Angle));
    }
    void Press(string name) { Get<Button>(name).RaiseEvent(new RoutedEventArgs(Button.ClickEvent)); }
    public static void Check(string path,string runtime,string dashboard,string export) {
        using(var t=new Tray(path,runtime,dashboard)) {
            if(Environment.GetEnvironmentVariable("TRAY_TEST_MONITORS")=="1"){ t.CheckMonitors(); return; }
            // External focus changes during capture must not dismiss the test window.
            t.win.Deactivated-=t.OnDeactivated;
            t.desktopFolder=Path.Combine(export,"Desktop Test");
            t.menuFolder=Path.Combine(export,"Programs Test");
            t.Show(); t.Pump(); t.CheckDpi();
            if(!t.icon.Visible || !t.win.IsVisible) throw new Exception("Hidden");
            if(t.current==null)throw new Exception(t.Get<TextBlock>("Notice").Text);
            var demo=new Sample {sid=t.current.sid,title=t.current.title,screenMatched=true,
                used=t.current.used,window=t.current.window,limit=t.current.limit,warning=t.current.warning,
                time=t.current.time,compact=t.current.compact,usage=t.current.usage,
                requestModel="Astra",requestEffort="Medium",advice="Sol Medium",
                adviceConfidence="높음",adviceStyle="균형형",advicePolicy="Plus",adviceComparison="모델 낮추기 · 추론 일치",adviceDetail="여러 파일 변경 후속 작업"};
            demo.inputPreferred=true;demo.screenMatched=false;
            if(t.SelectionLabel(demo)!="입력 우선")throw new Exception("Input override");
            demo.inputPreferred=false;demo.screenMatched=true;
            if(t.SelectionLabel(demo)!="최근 화면")throw new Exception("Route fallback");
            demo.windowMatched=true;
            if(t.SelectionLabel(demo)!="현재 화면")throw new Exception("Window selection");
            var gate=new AdviceAlerts {started=1000};
            Action<long,string> expect=(stamp,expected)=>{
                demo.adviceStamp=stamp;
                if(gate.Decide(demo,stamp,"today")!=expected)throw new Exception("Alert "+stamp);
            };
            expect(999,null);expect(1001,"더 가벼운 설정 추천");expect(1001,null);
            expect(1800,null);
            demo.adviceComparison="추론 높이기";demo.advice="Astra High";
            expect(1801,"더 높은 설정 추천");
            demo.adviceComparison="모델 낮추기 · 추론 높이기";demo.advice="Sol High";
            expect(1810,null);gate.muted="today";expect(2500,null);
            gate.level=1;gate.muted="yesterday";demo.adviceConfidence="보통";expect(2501,null);
            gate.level=2;expect(2502,"모델·추론 조정 제안");
            gate.level=0;expect(7000,null);
            gate.level=1;demo.adviceConfidence="높음";demo.adviceComparison="추천과 일치";expect(7001,null);
            demo.adviceComparison="모델 낮추기 · 추론 일치";demo.advice="Sol Medium";
            if(gate.Decide(demo,7100,"today")!=null)throw new Exception("Old prompt");
            expect(7101,"더 가벼운 설정 추천");
            gate.Failed();expect(7102,"더 가벼운 설정 추천");
            expect(7103,null);
            if(gate.reason!="같은 변경 1시간 이내")throw new Exception("Duplicate reason");
            var other=new Sample {sid="another-chat",adviceStamp=t.alerts.started+1,
                requestModel="Sol",requestEffort="Medium",advice="Sol Medium",
                adviceConfidence="높음",adviceComparison="추천과 일치"};
            t.alerts.started-=2;other.adviceStamp=t.alerts.started+1;
            var result=new Reply {current=demo,pending=new[]{other}};
            t.ReviewPending(result);
            t.ReviewPending(result);
            if(t.historyLines.Count!=1 || !t.historyLines[0].Contains("추천과 일치") ||
               File.ReadAllText(t.logPath).Contains(other.sid))throw new Exception("Pending log");
            var hours=new Preferences{quiet=true,quietStart=1320,quietEnd=480};
            if(!QuietAt(hours,1320)||!QuietAt(hours,60)||QuietAt(hours,480)||QuietAt(hours,1319))
                throw new Exception("Quiet hours");
            var pair=new Reply{coreNew=true,trayNew=true,latestCore="1.9.0",latestTray="1.9.0",sha=new string('a',40)};
            if(Eligible(hours,pair))throw new Exception("Automatic install default");
            hours.autoInstall=true;
            if(!Eligible(hours,pair))throw new Exception("Automatic install opt-in");
            pair.trayNew=false;
            if(Eligible(hours,pair))throw new Exception("Partial auto install");
            Console.WriteLine("Advice alert checks passed");
            t.timer.Stop(); // Keep live polling from replacing the comparison fixture.
            t.Paint(demo,false,false);
            if(t.Get<StackPanel>("AdvicePanel").Visibility!=Visibility.Visible ||
               t.Get<TextBlock>("AdviceHeading").Text!="추천 · Plus 정책" ||
               t.Get<TextBlock>("RequestSetting").Text!="Astra · Medium" ||
               t.Get<TextBlock>("Confidence").Text!="신뢰도 높음" ||
               t.Get<TextBlock>("AdviceComparison").Text!=demo.adviceComparison ||
               t.Get<TextBlock>("Advice").Text!="Sol · Medium")throw new Exception("Advice display");
            demo.personalToken="preview";demo.personalTask="검증";demo.personalBias=0;
            demo.personalModel=1;demo.personalVote=-1;demo.projectName="샘플 프로젝트";
            demo.personalUsage="최근 6건 · 최다 Astra Medium 4건 · 불일치 2건";
            demo.personalVotes="최근 평가 3건 · 가볍게 2 · 적절 1 · 높게 0";
            demo.personalNote="기본 Astra High → Sol Medium";
            t.Paint(demo,false,false);t.Press("PersonalShow");
            if(t.Get<StackPanel>("PersonalBody").Visibility!=Visibility.Visible)throw new Exception("Personal open");
            t.Capture(export,"model-comparison");
            t.Press("CompactView");t.Pump();
            if(t.Get<StackPanel>("DashboardDetails").IsVisible || t.Get<StackPanel>("AdviceExtras").IsVisible ||
               !t.Get<TextBlock>("Advice").IsVisible)throw new Exception("Compact comparison");
            t.Capture(export,"compact");
            t.Press("CompactView");t.Pump();
            if(!t.Get<StackPanel>("DashboardDetails").IsVisible)throw new Exception("Restore details");
            t.Press("PersonalShow");
            t.Capture(export,"dashboard");
            if(!t.Get<Grid>("LimitScale").IsVisible ||
               !t.Get<TextBlock>("RemainingCaption").Text.Contains("%"))throw new Exception("Compression marker");
            demo.adviceDetail="결과 확인·검증";
            demo.personalNote=null;
            demo.personalModel=-1;
            t.Paint(demo,false,false);
            t.explanationKey=t.ExplanationKey(demo);
            t.ShowExplanation(new Reply {explanation="결과 확인·검증 · 난이도 3/5\nPlus 정책 기본  Sol Medium\n균형형 적용  Sol Medium\n허용 범위  Terra~Astra · Low~High\n범위 적용  Sol Medium\n요청 당시 개인화  검증 · 보정 +0\n최종 추천  Sol Medium",
                personalAnalysis="검증\n가볍게 2 · 적절 1 · 높게 0\n다음 요청의 평가 반영  한 단계 낮게\n추천 일치 4/6건 (67%)\n최다 사용  Astra Medium · 4건"});
            t.Capture(export,"explain");
            demo.personalToken=null;t.Paint(demo,false,false);
            if(t.Get<StackPanel>("ExplainBody").IsVisible || t.Get<TextBlock>("ProfileText").Text!="")
                throw new Exception("Explanation isolation");
            if(t.Get<StackPanel>("PersonalCard").Visibility!=Visibility.Collapsed)throw new Exception("Profile isolation");
            var originalReading=t.reading;
            t.reading=demo; t.PaintMini();
            if(String.IsNullOrWhiteSpace(t.Label("MiniConfidence").Text) || !t.Label("MiniAdvice").Text.Contains("Plus 정책") || !t.Label("MiniAdvice").Text.Contains("Sol · Medium") ||
               !t.Label("MiniAdvice").Text.Contains("Astra · Medium"))throw new Exception("Mini comparison");
            t.reading=originalReading;
            demo.requestEffort=null;
            t.Paint(demo,false,false);
            if(t.Get<TextBlock>("RequestSetting").Text!="Astra · 미확인")throw new Exception("Unknown effort");
            t.Paint(t.current,false,false);
            t.timer.Start();
            if(t.Get<StackPanel>("AdvicePanel").Visibility!=Visibility.Collapsed)throw new Exception("Advice isolation");
            Console.WriteLine("Opened "+t.current.sid+" "+t.current.used+" / "+t.current.window+" "+t.Get<TextBlock>("Percent").Text+" left "+t.Get<TextBlock>("LeftCount").Text);
            int first=t.reader.Id;
            t.Press("Reload"); t.Pump();
            if(t.reader.Id!=first || t.current==null)throw new Exception("Worker reuse");
            t.reader.StandardInput.Close();
            if(!t.reader.WaitForExit(3000))throw new Exception("Worker EOF");
            t.Press("Reload"); t.Pump();
            if(t.reader.Id==first || t.current==null)throw new Exception("Worker restart");
            if(t.readerRestarts!=1)throw new Exception("Restart diagnostics");
            // Simulate EOF after a request has entered the pipe, before the reply.
            t.CloseReader();
            t.reader=Process.Start(new ProcessStartInfo(runtime,"-I -B -c \"import sys; sys.stdin.readline()\"") {
                UseShellExecute=false, CreateNoWindow=true, RedirectStandardInput=true, RedirectStandardOutput=true
            });
            t.Press("Reload"); t.Pump();
            if(t.readerRestarts!=2 || t.delayed || t.current==null)
                throw new Exception("In-flight EOF recovery");
            Console.WriteLine("Snapshot reuse / EOF / restart / in-flight recovery passed");
            var trace=new ScreenHistory();
            for(int i=0;i<7;i++) {
                var example=new Sample {sid="private-id"+i,title="private-title",selectionReason="reason"+i};
                trace.Observe(example); trace.Observe(null); trace.Observe(example);
            }
            var history=trace.Summary();
            if(history.Contains("private") || history.Contains("reason1") || !history.Contains("reason2") ||
               history.IndexOf("reason6")>=history.IndexOf("reason5") || !history.Contains("reason6"))
                throw new Exception("Automatic selection history");
            t.CheckWidget(); t.CheckRecovery(); t.CheckMeter();
            // Do not let the periodic snapshot replace the synthetic animation targets.
            t.timer.Stop();
            try {t.CheckMotion();} finally {t.timer.Start();}
            t.theme="dark";t.ApplyTheme();
            t.Press("OpenStats");t.Pump();
            if(!t.StatsOpen || t.statistics==null || t.statistics.reports[1].overall.chats!=5)
                throw new Exception("Statistics "+t.Get<TextBlock>("StatsLoading").Text);
            if(!t.Get<StackPanel>("Efficiency").IsVisible || !t.Get<TextBlock>("EfficiencyInfo").Text.Contains("기록당 평균"))
                throw new Exception("Efficiency");
            t.Capture(export,"statistics");
            if(!t.Get<TextBlock>("MatchSummary").Text.Contains("%"))throw new Exception("Match summary");
            t.Press("MatchJump");t.Pump();
            if(t.insightTab!=3)throw new Exception("Jump to routing");
            t.Press("UsageView");t.Pump();
            var coverage=t.statistics.coverage;
            int savedSkip=coverage.accountSkipped, savedEvidence=coverage.accountEvidence;
            coverage.accountSkipped=2;coverage.accountEvidence=3;t.DrawStats();
            if(!t.Get<TextBlock>("StatsCoverage").ToolTip.ToString().Contains("최근 대화 3개"))
                throw new Exception("Missing account recovery explanation");
            coverage.accountSkipped=savedSkip;coverage.accountEvidence=savedEvidence;t.DrawStats();
            t.Press("CompareView");t.Pump();
            var insight=t.Get<StackPanel>("InsightRows").Children;
            int firstChat=0;
            while(firstChat<insight.Count && !(insight[firstChat] is Button))firstChat++;
            if(firstChat==insight.Count)throw new Exception("Missing ranking");
            ((Button)insight[firstChat]).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));t.Pump();
            if(!insight[firstChat+1].IsVisible)throw new Exception("Chat detail");
            t.Capture(export,"comparison");
            t.Press("AdviceView");t.Pump();
            if(!((TextBlock)insight[0]).Text.Contains("추정"))throw new Exception("Advice");
            t.Capture(export,"advice");
            t.Press("ModelView");t.Pump();
            var routing=t.statistics.reports[1].overall.routing;
            if(t.insightTab!=3 || routing==null || routing.compared!=35 || routing.higher!=3 ||
                routing.eligible!=1200 || routing.scenario[1]!=300 || insight.Count<10)
                throw new Exception("Routing and savings");
            if(!routing.modelMatches.HasValue || !routing.effortMatches.HasValue ||
               routing.modelMatches.Value<routing.same || routing.effortMatches.Value<routing.same ||
               !(routing.eligibleTurns>0) || !(routing.eligiblePct>0) || !routing.excludedTurns.HasValue)
                throw new Exception("Model and reasoning breakdown");
            if(routing.performance==null || !Array.Exists(routing.performance,x=>x.Contains("이전 대비")) ||
                !Array.Exists(routing.performance,x=>x.Contains("보정 전 ")))throw new Exception("Recommendation performance");
            t.Capture(export,"routing");
            t.Press("WeekView");t.Pump();
            if(t.statsPeriod!=2 || t.insightTab!=4 || !((TextBlock)insight[0]).Text.Contains("주간 리포트"))
                throw new Exception("Weekly report");
            t.Capture(export,"weekly");
            t.Press("Stats3");t.Pump();
            if(t.insightTab!=4 || !((TextBlock)insight[0]).Text.Contains("주간 리포트"))throw new Exception("Last week");
            t.Press("Stats1");t.Pump();
            if(t.insightTab!=0)throw new Exception("Period change");
            t.Press("UsageView");t.Pump();
            t.Press("StatsNext");t.Pump();
            if(t.Get<StackPanel>("StatsList").Children.Count!=1)throw new Exception("Stats pagination");
            t.Press("StatsPrev");
            ((Button)t.Get<StackPanel>("StatsList").Children[0]).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            if(t.statsFocus==null || t.statsFocus.chats!=1)throw new Exception("Statistics filter");
            t.theme="light";t.ApplyTheme();t.Capture(export,"statistics-project");
            string filter=t.statsFocus.projectKey;
            t.Press("Stats2");t.Pump();
            if(t.statsFocus==null || t.statsFocus.projectKey!=filter)throw new Exception("Project switch");
            t.Press("StatsReset");
            for(int i=0;i<6;i++){
                t.Press("Stats"+i);t.Pump();
                if(t.Get<System.Windows.Controls.Primitives.UniformGrid>("StatsBars").Children.Count!=t.statistics.reports[i].overall.bars.Length)
                    throw new Exception("Statistics graph");
            }
            t.Press("Reload");t.Pump();t.Press("OpenStats");t.Pump();
            if(t.StatsOpen || t.statistics!=null || !t.Get<StackPanel>("Overview").IsVisible)throw new Exception("Statistics return");
            Console.WriteLine("6 periods, efficiency, chart, project filter, pagination, reload, return passed");
            t.theme="light"; t.ApplyTheme(); t.Capture(export,"light");
            t.theme="dark"; t.ApplyTheme(); t.Press("Expand"); t.Capture(export,"dark");
            if(!t.Get<StackPanel>("Details").IsVisible)throw new Exception("Details");
            var button=t.Get<Button>("Expand");
            if(button.ActualHeight!=40 || button.Padding!=new Thickness(12,0,12,0) ||
               t.Get<TextBlock>("ExpandLabel").Text!="실측 내역 접기")throw new Exception("Accordion");
            t.Press("Expand"); t.Press("Expand"); t.Press("Expand"); t.Pump();
            if(t.Get<StackPanel>("Details").IsVisible ||
               t.Get<TextBlock>("ExpandLabel").Text!="실측 내역 보기" ||
               ((RotateTransform)t.Get<TextBlock>("Chevron").RenderTransform).Angle!=0)
                throw new Exception("Interrupted collapse");
            t.CheckAnalysis(export);
            t.CheckPicker();
            t.Press("SelectChat"); t.Pump();
            var items=t.Get<StackPanel>("Options").Children;
            if(items.Count!=4 || t.SelectionKey!="@screen" || t.Get<TextBlock>("Mode").Text!="최근 화면")
                throw new Exception("Screen default");
            ((Button)items[1]).RaiseEvent(new RoutedEventArgs(Button.ClickEvent)); t.Pump();
            if(t.SelectionKey!="" || t.Get<TextBlock>("Mode").Text!="최근 입력")throw new Exception("Recent mode");
            t.Press("SelectChat"); t.Pump();
            ((Button)items[0]).RaiseEvent(new RoutedEventArgs(Button.ClickEvent)); t.Pump();
            if(t.SelectionKey!="@screen")throw new Exception("Screen mode");
            t.Press("SelectChat"); t.Pump();
            CheckCache((TextBlock)((Button)items[1]).Content);
            Console.WriteLine("Choices "+items.Count);
            ((Button)items[items.Count-1]).RaiseEvent(new RoutedEventArgs(Button.ClickEvent)); t.Pump();
            if(t.pickerOpen || t.Get<Border>("Picker").IsVisible || t.current==null||t.current.sid!=t.selected)throw new Exception("Switch failed");
            Console.WriteLine("Selected "+t.current.sid+" "+t.current.used);
            if(Environment.GetEnvironmentVariable("CONTEXT_TEST_SWITCHES")=="1") {
                for(int turn=0; turn<120; turn++) {
                    var oldId=t.current.sid;
                    t.Press("SelectChat"); t.Pump();
                    var buttons=t.Get<StackPanel>("Options").Children;
                    if(!t.pickerOpen || buttons.Count!=4)throw new Exception("Missing test chats");
                    ((Button)buttons[2+turn%2]).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                    t.Pump(450);
                    for(int retry=0;retry<20 && (t.current==null || t.current.sid!=t.selected);retry++)t.Pump(100);
                    var expected=turn%2==0?151164:21987;
                    var percent=turn%2==0?"58.5%":"8.5%";
                    var text=t.Get<TextBlock>("Percent");
                    if(t.pickerOpen || t.current==null || t.current.sid==oldId || t.current.sid!=t.selected ||
                       t.current.used!=expected || !text.IsVisible || text.Text!=percent)
                        throw new Exception("Switch "+turn+" "+text.Text);
                }
                Console.WriteLine("WPF picker: 120 verified switches");
            }
            t.Press("Settings"); t.Capture(export,"settings");
            if(t.setting==null)throw new Exception("Cannot read settings");
            t.Press("WidgetMode1"); t.Pump();
            var preview=t.widgetPreview;
            var detail=(TextBlock)preview.FindName("WidgetCompare");
            if(detail.Text!="Astra M  →  Sol L" || !detail.IsVisible || ((TextBlock)preview.FindName("WidgetLeft")).IsVisible)
                throw new Exception("Recommendation preview");
            var chatLabel=(TextBlock)preview.FindName("WidgetTitle");
            if(chatLabel.IsVisible || chatLabel.Text!="")throw new Exception("Title privacy default");
            t.Press("WidgetTitleToggle");t.Pump();
            if(!chatLabel.IsVisible || chatLabel.Text!="작업표시줄 위젯 검증")throw new Exception("Title preview");
            t.Capture(export,"widget-recommend");
            t.Press("WidgetMode2");t.Press("WidgetTheme");t.Press("WidgetDisplay");t.Pump();
            if(!((TextBlock)preview.FindName("WidgetLeft")).Text.Contains("93,636") || t.layoutDisplay==0)
                throw new Exception("Expanded preview");
            var remaining=(TextBlock)preview.FindName("WidgetLeft");
            if(!chatLabel.IsVisible || !detail.IsVisible || !remaining.IsVisible ||
               chatLabel.ActualHeight+detail.ActualHeight+remaining.ActualHeight>40)throw new Exception("Title fit");
            t.Capture(export,"widget-expanded");
            t.Press("WidgetOpacity");t.Press("Cancel");t.Pump();t.Press("Settings");t.Pump();
            if(t.layoutTitle || t.layoutMode!=0 || t.layoutOpacity!=100 || t.layoutTheme!=0 || t.layoutDisplay!=0)
                throw new Exception("Cancel widget edits");
            Console.WriteLine("Three widget modes, theme, monitor, opacity and cancel passed");
            var scroll=t.Get<ScrollViewer>("PageScroll");
            scroll.MaxHeight=460;t.Pump();
            scroll.ScrollToBottom();t.Pump();
            if(scroll.VerticalOffset<=0 || !t.Get<Button>("Save").IsVisible ||
               t.Get<Button>("Save").TranslatePoint(new Point(),t.win).Y<scroll.ActualHeight)
                throw new Exception("Pinned settings actions");
            scroll.MaxHeight=Double.PositiveInfinity;scroll.ScrollToTop();t.Pump();
            var search=t.Get<TextBox>("FindSetting");
            search.Text="개인화";t.Pump();
            var links=t.Get<StackPanel>("FindResults");
            if(links.Children.Count!=1)throw new Exception("Search links");
            t.Capture(export,"search");
            ((Button)links.Children[0]).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));t.Pump();
            if(!t.Get<StackPanel>("AdvicePage").IsVisible || search.Text!="")throw new Exception("Search navigation");
            t.Press("GeneralTab");t.Pump();
            foreach(string term in new[]{"저부하","방해 금지","자동 설치","학습 자료","기본 설정 백업"}) {
                search.Text=term;t.Pump();
                if(links.Children.Count==0 || !(links.Children[0] is Button))throw new Exception("Search "+term);
            }
            search.Text="no-such-setting";t.Pump();
            if(!(links.Children[0] is TextBlock))throw new Exception("Empty results");
            t.Press("ClearSearch");t.Pump();
            Console.WriteLine("Compact, match shortcut and settings search passed");
            t.Press("GeneralTab");
            t.RegisterMenuOnce(Path.Combine(export,"menu-created.txt"));
            if(!File.Exists(LinkPath(t.menuFolder)) || !File.Exists(Path.Combine(export,"menu-created.txt")))
                throw new Exception("Automatic menu registration");
            t.Press("DesktopLink"); t.Press("MenuLink"); t.Press("DesktopLink");
            foreach(var folder in new[]{t.desktopFolder,t.menuFolder}) {
                dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell",true));
                var file=LinkPath(folder);
                if(!File.Exists(file))throw new Exception("Missing test shortcut");
                dynamic shortcut=shell.CreateShortcut(file);
                if(shortcut.Description!=LinkOwner || !shortcut.IconLocation.StartsWith(Path.Combine(path,"ContextNotifier.ico"),StringComparison.OrdinalIgnoreCase) || shortcut.Arguments!="-I -B \""+Path.Combine(path,"tray.pyw")+"\"" ||
                   !String.Equals(shortcut.TargetPath,Path.Combine(Path.GetDirectoryName(runtime),"pythonw.exe"),StringComparison.OrdinalIgnoreCase))
                    throw new Exception("Wrong shortcut");
            }
            t.slot=new System.Drawing.Rectangle(1,1,100,22);
            t.taskbar=new IntPtr(111);
            bool handled=false;
            t.ExplorerMessage(IntPtr.Zero,t.taskbarCreated,IntPtr.Zero,IntPtr.Zero,ref handled);
            t.Pump(100);
            if(!t.slot.IsEmpty || t.taskbar!=IntPtr.Zero || !t.icon.Visible)throw new Exception("Explorer recovery");
            t.DisplayLaunch("stale");
            if(t.Get<TextBlock>("LaunchState").Text!="경로 복구 필요")throw new Exception("Launch status");
            t.DisplayLaunch("ok");
            t.Capture(export,"launch");
            Console.WriteLine("Temporary Desktop and Programs links, launch status and reset passed");

            if(t.Get<StackPanel>("AdviceArea").Visibility!=Visibility.Visible || t.On("SuggestOn"))
                throw new Exception("Advice opt-in");
            t.Press("SuggestOn"); t.Press("AdviceSettings");
            Action<int,int> pick=(row,col)=>((Button)t.Get<Panel>("Choice"+row).Children[col]).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            if(!t.On("SuggestOn") || t.picks[0]!=1 || !t.Get<StackPanel>("AdvicePage").IsVisible)throw new Exception("Advice defaults");
            pick(0,2);pick(1,2);pick(2,1);pick(4,0);pick(3,1);
            if(t.picks[1]!=1 || t.picks[4]!=1)throw new Exception("Advice crossed bounds");
            pick(2,2);pick(4,2);
            if(!t.setting.supportsPersonal || t.setting.personalEnabled)throw new Exception("Personal defaults");
            t.Press("PersonalSwitch");t.Pump();
            if(!t.setting.personalEnabled)throw new Exception("Personal enable");
            t.Press("PersonalSwitch");t.Pump();
            if(t.setting.personalEnabled)throw new Exception("Personal disable");
            if(t.alertLevel!=2 || t.alertInterval!=10)throw new Exception("Alert defaults");
            t.Press("AlertLevel");t.Press("AlertInterval");
            t.Press("AlertLog");
            if(t.Get<TextBox>("AlertHistory").Visibility!=Visibility.Visible)throw new Exception("Alert history");
            if(Environment.GetEnvironmentVariable("TRAY_TEST_ALERT")=="1") {
                t.Press("AlertTest");t.Pump(2200);
                if(!File.ReadAllText(t.logPath).Contains("테스트 · 전송 요청 완료"))throw new Exception("Test notification");
                Console.WriteLine("Test notification: "+String.Join(" | ",t.historyLines.ToArray()));
            }
            t.Get<TextBox>("AlertHistory").BringIntoView();t.Pump();
            t.Capture(export,"preferences");
            t.Press("AlertLog");
            t.Press("Save"); t.Pump(); t.Press("Settings"); t.Pump();
            if(t.alertLevel!=3 || t.alertInterval!=30 || !File.Exists(t.alertPath))throw new Exception("Alert save");
            if(t.picks[0]!=2 || t.picks[1]!=1 || t.picks[3]!=1 || !t.On("SuggestOn"))throw new Exception("Advice persistence");
            t.Press("AdviceSettings");pick(0,0);t.Press("Cancel");t.Pump();
            t.Press("Settings");t.Pump();
            if(t.picks[0]!=2)throw new Exception("Advice cancel");
            t.Press("AdviceSettings");t.Press("AdviceReset");t.Press("AdviceBack");
            if(t.alertLevel!=2 || t.alertInterval!=10 || t.picks[0]!=1 || t.picks[1]!=0 || t.picks[3]!=0)throw new Exception("Advice reset");
            t.Press("SuggestOn"); t.Press("Save"); t.Pump(); t.Press("Settings"); t.Pump();
            Console.WriteLine("Recommendation style, ranges, save, cancel and reset passed");
            if(t.setting.profiles!=null && File.Exists(Path.Combine(Path.GetDirectoryName(dashboard),"hooks","handoff.py"))) {
                t.Press("ChatsTab"); t.Pump();
                if(t.chatList==null || t.chatList.planned.Length!=3 || t.chatList.blocked.Length!=0)
                    throw new Exception("Preview failed: "+t.Get<TextBlock>("ListInfo").Text);
                t.Capture(export,"archive");
                var firstRow=(DockPanel)t.Get<StackPanel>("ChatRows").Children[0];
                ((Button)firstRow.Children[0]).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));t.Pump();
                if(t.chatList.planned.Length!=2 || t.chatList.blocked.Length!=1)throw new Exception("Exclude");
                t.Press("Blocked"); t.Pump();
                t.Press("Protect"); t.Pump();
                if(t.chatList.blocked.Length!=2 || !t.chatList.selectedChat.excluded)throw new Exception("Protect");
                t.Capture(export,"excluded");
                t.Press("ProjectTab");t.Pump();
                if(t.projectData==null)throw new Exception(t.Get<TextBlock>("ProjectStatus").Text);
                if(t.projectData.chatCount!=2 || t.projectData.noteCount!=1 || t.projectData.excludedCount!=1 ||
                   t.projectData.projectRows.Length!=2)throw new Exception("Project totals");
                var anchor=t.selected;
                t.Press("OrderUsage");t.Pump();
                if(t.projectData==null || t.projectData.projectRows==null || t.projectData.projectRows.Length!=2)
                    throw new Exception("OrderUsage failed: "+t.Get<TextBlock>("ProjectStatus").Text);
                if(t.projectData.projectRows[0].used!=151164)throw new Exception("Rate sorting");
                t.Press("OrderRemaining");t.Pump();
                if(t.projectData==null || t.projectData.projectRows==null || t.projectData.projectRows.Length!=2)
                    throw new Exception("OrderRemaining failed: "+t.Get<TextBlock>("ProjectStatus").Text);
                if(t.projectData.projectRows[0].remaining!=93636)throw new Exception("Remaining sort");
                t.Capture(export,"project");
                var projectButton=(Button)t.Get<StackPanel>("ProjectList").Children[0];
                projectButton.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));t.Pump();
                if(t.projectData.projectRows.Length!=1 || t.projectData.projectRows[0].usage.output_tokens!=684 ||
                   t.projectDetail==null || t.selected!=anchor)throw new Exception("Project detail");
                t.Capture(export,"project-detail");
                t.Press("ProjectBack");t.Pump();
                if(t.projectDetail!=null || t.projectOrder!="remaining" || t.selected!=anchor)throw new Exception("Project return");
                t.Press("OrderRecent");t.Pump();
                t.Press("ProjectAuto");t.ProjectTick();
                if(t.projectBusy || t.projectAuto)throw new Exception("Pause refresh");
                var oldProject=t.projectData;
                t.Get<TextBox>("ProjectQuery").Text="입력 중";
                t.Press("ProjectAuto");t.ProjectTick();
                if(t.projectBusy)throw new Exception("Query edit should pause background updates");
                t.Get<TextBox>("ProjectQuery").Text="";
                t.Press("ProjectAuto");
                t.Press("ProjectAuto");t.ProjectTick();
                for(int i=0;t.projectBusy && i<25;i++)t.Pump();
                if(t.projectBusy || t.projectData==null || oldProject==t.projectData)throw new Exception("Refresh project");
                t.ProjectTick();
                if(t.projectBusy)throw new Exception("Duplicate refresh");
                t.projectDue=DateTime.MinValue;
                t.ProjectTick();
                t.Press("OrderUsage");t.Pump();
                if(t.projectData==null || t.projectData.projectRows==null || t.projectData.projectRows.Length!=2)
                    throw new Exception("OrderUsage failed: "+t.Get<TextBlock>("ProjectStatus").Text);
                for(int i=0;t.projectBusy && i<25;i++)t.Pump();
                if(t.projectBusy || t.projectOrder!="usage" || t.projectData.projectRows[0].used!=151164)
                    throw new Exception("Stale automatic read replaced sort");
                if(Level(new Sample{used=90,window=100,warning=90})!=2 || Level(new Sample{used=71,window=100,warning=90})!=1 ||
                   Level(new Sample{used=80,window=100,multi=true,limit=95,early=75,urgent=90})!=3 ||
                   Level(new Sample{used=20,window=100})!=0 || Level(new Sample())!=-1)throw new Exception("Dashboard levels");
                Console.WriteLine("Project sort, detail, return and automatic refresh passed");
                t.Press("ProjectNotes");t.Pump();
                if(t.projectData.matched!=1 || !t.projectData.projectRows[0].hasNote)throw new Exception("Notes filter");
                t.Press("ProjectExcluded");t.Pump();
                if(t.projectData.matched!=1 || !t.projectData.projectRows[0].excluded)throw new Exception("Exclusions filter");
                t.Get<TextBox>("ProjectQuery").Text="리포트";
                t.Press("ProjectAll");t.Pump();
                if(t.projectData.matched!=1 || t.projectData.projectRows[0].used!=151164)throw new Exception("Project search");
                t.Press("ProjectRefresh");t.Pump();
                if(t.projectData.matched!=1)throw new Exception("Project refresh");
                t.Press("ChatsTab");t.Pump();t.Press("Blocked");t.Pump();
                t.projectDue=DateTime.MinValue;t.ProjectTick();
                if(t.projectBusy)throw new Exception("Background refresh outside project tab");
                Console.WriteLine("Project totals, search, filters and refresh passed");
                t.Press("Protect");t.Pump();
                var blockedRow=(DockPanel)t.Get<StackPanel>("ChatRows").Children[0];
                ((Button)blockedRow.Children[0]).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));t.Pump();
                if(t.chatList.blocked.Length!=0 || t.chatList.planned.Length!=3)throw new Exception("Restore candidate");
                t.Press("Notes"); t.Pump();
                if(t.chatList==null)throw new Exception("Notes "+t.Get<TextBlock>("ListInfo").Text);
                if(t.chatList.notes.Length!=1 || !t.chatList.notes[0].body.Contains("모바일"))throw new Exception("Notes");
                t.Press("ThisProject"); t.Pump();
                if(t.chatList==null)throw new Exception("ThisProject "+t.Get<TextBlock>("ListInfo").Text);
                t.Get<TextBox>("NoteQuery").Text="로그인"; t.Press("FindNote"); t.Pump();
                if(t.chatList==null)throw new Exception("FindNote "+t.Get<TextBlock>("ListInfo").Text);
                if(t.chatList.total!=1)throw new Exception("Search");
                t.Press("PinNote"); t.Pump();
                if(t.chatList==null)throw new Exception("PinNote "+t.Get<TextBlock>("ListInfo").Text);
                if(!t.chatList.notes[0].pinned)throw new Exception("Pin");
                t.Capture(export,"handoff");
                t.Press("PinNote"); t.Pump();
                if(t.chatList==null)throw new Exception("PinNote "+t.Get<TextBlock>("ListInfo").Text);
                t.Press("Recommend"); t.Press("SaveNotes"); t.Pump();
                if(t.chatList==null)throw new Exception("SaveNotes "+t.Get<TextBlock>("ListInfo").Text);
                if(t.chatList.recommend || t.chatList.notes[0].pinned)throw new Exception("Recommendation");
                t.Press("Audit"); t.Pump();
                if(t.chatList==null)throw new Exception("Audit "+t.Get<TextBlock>("ListInfo").Text);
                if(t.chatList.notes.Length!=0)throw new Exception("Empty audit");
                Console.WriteLine("Preview, exclusions, restore and handoff passed");
            }
            t.Press("PolicyTab"); t.Capture(export,"policies");
            if(t.setting.profiles!=null) {
                if(t.setting.profiles.Length!=3 || t.On("Smart") || t.On("Multi"))throw new Exception("Default rules");
                t.Press("ProjectRule"); t.Press("OverrideRule"); t.Press("Multi"); t.Press("Smart");
                t.Get<TextBox>("Early").Text="96"; t.Press("Save");
                if(!t.Get<TextBlock>("Notice").IsVisible)throw new Exception("Stage order");
                t.Get<TextBox>("Early").Text="82"; t.Press("ChatRule");
                if(!t.On("Multi") || t.Get<StackPanel>("RuleFields").IsEnabled)throw new Exception("Inheritance");
                t.Press("OverrideRule"); t.Press("ShowCaution"); t.Press("ProjectRule"); t.Capture(export,"rules");
                t.Press("GlobalRule");
            }
            if(t.setting.supportsOptions) {
                t.Get<TextBox>("Days").Text="0"; t.Press("Save");
                if(!t.Get<TextBlock>("Notice").IsVisible)throw new Exception("Day validation");
                t.Get<TextBox>("Days").Text="45";
                t.Press("Warn");
            }
            t.Press("UpdateTab"); t.Capture(export,"updates");
            t.Press("Diagnose"); t.Pump();
            if(!t.Get<Button>("CopyDiagnosis").IsEnabled || !t.Get<TextBlock>("Diagnosis").Text.Contains("DB 검사") || !t.Get<TextBlock>("Diagnosis").Text.Contains("추천 표시"))
                throw new Exception("Diagnostics "+t.Get<TextBlock>("Diagnosis").Text);
            t.Capture(export,"diagnostics");
            string savedCore=t.setting.core;
            t.setting.core="0.9.0";
            t.ShowVersions();
            if(!t.Get<TextBlock>("Versions").Text.Contains("조합 확인 필요"))throw new Exception("Version pair");
            t.setting.core=savedCore;
            t.ShowVersions();
            t.failures=2; t.lastFailure=DateTime.UtcNow;
            if(!t.DeferSnapshot())throw new Exception("Backoff");
            t.lastFailure=DateTime.UtcNow.AddSeconds(-65);
            if(t.DeferSnapshot())throw new Exception("Retry");
            t.failures=0; t.lastFailure=default(DateTime);
            if(!t.Get<TextBlock>("Versions").Text.Contains("2.0.0"))throw new Exception("Versions");
            t.release=new Reply {coreNew=true,trayNew=true,latestCore="2.0.0",latestTray="2.0.0"};
            t.ShowVersions(); t.Pump();
            if(!t.Get<Button>("InstallAll").IsVisible || !t.Get<Button>("InstallTray").IsVisible)
                throw new Exception("Update buttons");
            t.release=null;
            t.Press("AutoInstall");
            t.Press("Automatic");
            if(t.On("AutoInstall") || t.Get<Button>("AutoInstall").IsEnabled)throw new Exception("Install dependency");
            t.Press("GeneralTab"); t.Press("Eco");
            if(!t.Get<TextBlock>("EcoHint").Text.Contains("30초"))throw new Exception("Eco hint");
            t.Press("Eco");t.Press("MotionOn");
            if(t.On("WatchOn") || !t.Get<Button>("WatchOn").IsVisible)throw new Exception("Watch default");
            t.Press("WidgetMode2");t.Press("WidgetTheme");t.Press("WidgetOpacity");
            t.Press("WatchOn"); t.Press("Save"); t.Pump();
            if(t.Editing || t.options.automatic || t.options.motion)throw new Exception("Save failed "+t.Get<TextBlock>("Notice").Text);
            t.Press("Settings"); t.Pump();
            if(t.layoutMode!=2 || t.layoutOpacity!=85 || t.layoutTheme!=1)
                throw new Exception("Saved widget settings");
            if(!t.On("WatchOn") || t.On("Automatic") || t.On("MotionOn") || (t.setting.supportsOptions &&
               (t.On("Warn") || t.Get<TextBox>("Days").Text!="45")))throw new Exception("Persistence");
            if(t.setting.profiles!=null) {
                t.Press("PolicyTab"); t.Press("ChatRule");
                if(!t.On("Smart") || t.On("ShowCaution") || t.Get<TextBox>("Early").Text!="82" ||
                    t.current.warning!=200736 || t.current.urgent!=232560 || t.current.caution.HasValue)
                    throw new Exception("Scoped settings");
                t.Press("OverrideRule"); t.Press("Save"); t.Pump();
                if(t.current.caution!=171360)throw new Exception("Restore project");
                t.Press("Settings"); t.Pump(); t.Press("PolicyTab"); t.Press("ProjectRule");
                t.Press("OverrideRule"); t.Press("Save"); t.Pump();
                if(t.current.multi || t.current.warning!=220320)throw new Exception("Restore global");
                t.Press("Settings"); t.Pump();
                Console.WriteLine("Global, project, chat, thresholds and restore passed");
            }
            Console.WriteLine("Settings pages, validation, save and persistence passed");
            if(MaxCompactSetting(258400)!=400000 || MaxCompactSetting(500000)!=500000 ||
               MaxCompactSetting(0)!=0)throw new Exception("Compact range");
            foreach(string label in new[]{"30만","40만"}) {
                foreach(Button b in t.Get<WrapPanel>("Presets").Children)
                    if((string)b.Content==label)b.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                if(t.Get<TextBox>("Amount").Text!=label.Substring(0,2)+"0000")
                    throw new Exception("Missing compact preset "+label);
            }
            t.Get<TextBox>("Amount").Text="1"; t.Press("Save");
            if(!t.Get<TextBlock>("Notice").IsVisible)throw new Exception("Range guard");
            t.Press("Cancel"); t.Pump();
            t.OnDeactivated(t.win,EventArgs.Empty); t.Pump();
            if(t.win.IsVisible)throw new Exception("Deactivate");
            t.Show(); t.Pump();
            t.Press("Dismiss"); t.Pump(); if(t.win.IsVisible || t.timer.IsEnabled)throw new Exception("Hide");
            t.Show(); t.Press("Reload"); t.Pump();
            if(t.current==null)throw new Exception("Reload");
            Console.WriteLine("Themes / details / select / settings / cancel / reopen / refresh passed");
            if(Environment.GetEnvironmentVariable("TRAY_TEST_WIDGET_ALERT")=="1")t.CheckWidgetAlerts();
        }
    }
 }
}
