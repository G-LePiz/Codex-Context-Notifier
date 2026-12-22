using System;
using System.IO;
using System.Text;
using System.Diagnostics;
using System.Globalization;
using System.Threading;
using System.Threading.Tasks;
using System.Runtime.InteropServices;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Threading;
using Microsoft.Win32;
using Forms = System.Windows.Forms;

namespace ContextNotifier {
 public sealed class Usage {
    public long? input_tokens, output_tokens, cached_input_tokens, reasoning_output_tokens;
 }
 public sealed class Sample {
    public long adviceStamp;
    public bool adviceRecovered, personalExcluded;
    public string adviceOrigin;
    public string syncHealth;
    public bool personalEnabled;
    public string personalToken, personalTask, personalUsage, personalVotes, personalNote, personalCalibration, personalEvidence, projectName;
    public int personalBias, personalModel;
    public int? personalVote;
    public string sid, title, time, compact;
    public bool outsideRecent;
    public string selectionReason;
    public string advice, adviceStatus, adviceConfidence, adviceStyle, advicePolicy, adviceDetail, requestModel, requestEffort, adviceComparison;
    public string Requested() {
        return (requestModel??"미확인")+" · "+(requestEffort??"미확인");
    }
    public string Suggested() {
        return (advice??"").Replace(" "," · ");
    }
    public long? used, window, limit, warning, caution, early, urgent;
    public bool multi, screenMatched, windowMatched, inputPreferred;
    public Usage usage;
 }
 public sealed partial class Reply {
    public double[][] points;
    public string[][] choices;
    public string revision, error, failure;
    public int screenSamples, screenFallbacks, screenSlow;
    public string screenMissSummary, screenLatency;
    public long? value;
    public bool missing, saved, navigating;
    public Sample current;
    public Sample[] pending;
 }
 public partial class Tray : IDisposable {
    readonly Window win;
    readonly Forms.NotifyIcon icon = new Forms.NotifyIcon();
    readonly DispatcherTimer timer = new DispatcherTimer();
    readonly string dir, python, themeFile, dashboard;
    readonly bool modern;
    string selected, theme = "system";
    bool recentOnly;
    string SelectionKey { get { return selected ?? (recentOnly ? "" : "@screen"); } }
    string SelectionLabel(Sample sample) {
        if(selected!=null)return "고정";
        if(recentOnly)return "최근 입력";
        if(sample!=null && sample.inputPreferred)return "입력 우선";
        if(sample!=null && sample.windowMatched)return "현재 화면";
        return sample!=null && sample.screenMatched?"최근 화면":"최근 입력";
    }
    string readingSelection;
    bool delayed;
    DateTime lastSuccess, lastFailure;
    int failures, readerRestarts;
    bool DeferSnapshot() {
        if(failures<2)return false;
        double seconds=Math.Min(60,10*(1<<Math.Min(3,failures-2)));
        var elapsed=(DateTime.UtcNow-lastFailure).TotalSeconds;
        return elapsed>=0 && elapsed<seconds;
    }
    bool readerStarted;
    string failureReason;
    static string FailureReason(string category) {
        switch(category) {
            case "busy": return "DB 사용 중";
            case "database": return "DB 읽기 오류";
            case "permission": return "파일 접근 권한";
            case "missing": return "파일 없음";
            case "format": return "데이터 형식";
            case "timeout": return "조회 시간 초과";
            case "worker": return "조회 프로세스 연결";
            default: return "로컬 조회 오류";
        }
    }
    // The hook stamps each prompt. Usage samples can change many times during one turn.
    sealed class AdviceAlerts {
        public int level=2, interval=10;
        public string muted="";
        public long started=DateTimeOffset.UtcNow.ToUnixTimeSeconds(), last;
        readonly System.Collections.Generic.Dictionary<string,long> seen=new System.Collections.Generic.Dictionary<string,long>();
        readonly System.Collections.Generic.Dictionary<string,long> sent=new System.Collections.Generic.Dictionary<string,long>();

        public string reason;
        long previous;
        string sentKey;
        public void Failed() {
            if(sentKey==null)return;
            last=previous;
            sent.Remove(sentKey);
            sentKey=null;
        }
        string Skip(string why) {reason=why;return null;}
        public string Decide(Sample d,long now,string today,bool quiet=false) {
            reason=null;
            if(d==null || String.IsNullOrEmpty(d.sid) || d.adviceStamp<=started ||
               d.adviceStamp>now || now-d.adviceStamp>90 || String.IsNullOrEmpty(d.advice) ||
               ((String.IsNullOrEmpty(d.requestEffort) || String.IsNullOrEmpty(d.requestModel)) && now-d.adviceStamp<30) ||
               String.IsNullOrEmpty(d.adviceComparison))return null;
            long stamp;
            if(seen.TryGetValue(d.sid,out stamp) && d.adviceStamp<=stamp)return null;
            if(seen.Count>=128)seen.Clear();
            seen[d.sid]=d.adviceStamp;
            int rank=Array.IndexOf(new[]{"높음","보통","낮음"},d.adviceConfidence);
            string change=d.adviceComparison;
            if(level==0)return Skip("추천 알림 꺼짐");
            if(muted==today)return Skip("오늘 일시 중지");
            if(quiet)return Skip("방해 금지 시간");
            if(change.Contains("미확인") || change.Contains("불가") || String.IsNullOrEmpty(d.requestEffort) ||
               String.IsNullOrEmpty(d.requestModel))return Skip("사용 설정 확인 불가");
            if(rank<0 || rank>=level)return Skip("신뢰도 기준 미달");
            bool up=change.Contains("높이기"),down=change.Contains("낮추기");
            if(!up && !down)return Skip("추천과 일치");
            string key=d.sid+"|"+d.Requested()+"|"+d.advice;
            if(sent.TryGetValue(key,out stamp) && now-stamp<3600)return Skip("같은 변경 1시간 이내");
            if(last>0 && now-last<interval*60)return Skip("최소 간격 이내");
            if(sent.Count>=256)sent.Clear();
            previous=last;sentKey=key;
            last=sent[key]=now;
            return up && down?"모델·추론 조정 제안":up?"더 높은 설정 추천":"더 가벼운 설정 추천";
        }
    }
    readonly AdviceAlerts alerts=new AdviceAlerts();
    int alertLevel, alertInterval;
    string alertPath, alertDetails;
    static string TodayKey() { return DateTime.Now.ToString("yyyyMMdd",CultureInfo.InvariantCulture); }
    void SetupAlerts(Forms.ContextMenuStrip menu) {
        var home=Environment.GetEnvironmentVariable("CODEX_HOME");
        if(String.IsNullOrEmpty(home))home=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),".codex");
        alertPath=Path.Combine(home,"plugins","data","context-notifier-context-notifier-local","tray-alerts.txt");
        try {
            if(File.Exists(alertPath)) {
                var rows=File.ReadAllLines(alertPath);
                int l,i;
                if(rows.Length>=3 && int.TryParse(rows[0],out l) && l>=0 && l<=3 &&
                   int.TryParse(rows[1],out i) && Array.IndexOf(new[]{0,10,30,60},i)>=0) {
                    alerts.level=l;alerts.interval=i;alerts.muted=rows[2];
                } else alerts.level=0;
            }
        } catch(IOException){ alerts.level=0; }
          catch(UnauthorizedAccessException){ alerts.level=0; }
        SetupHistory();
        var mute=new Forms.ToolStripMenuItem("오늘 추천 알림 끄기");
        menu.Opening+=delegate {mute.Checked=alerts.muted==TodayKey();};
        mute.Click+=delegate {
            if(!StoreAlerts(alerts.level,alerts.interval,alerts.muted==TodayKey()?"":TodayKey()))
                MessageBox.Show("추천 알림 설정을 저장하지 못했습니다.");
        };
        menu.Items.Add(mute);
        alertExpiry.Tick+=delegate {FinishAlert(true);};
        Click("AlertLevel",()=>{alertLevel=(alertLevel+1)%4;PaintAlerts();});
        Click("AlertInterval",()=>{
            alertInterval=alertInterval==0?10:alertInterval==10?30:alertInterval==30?60:0;
            PaintAlerts();
        });
    }
    bool StoreAlerts(int level,int interval,string mute) {
        if(level==alerts.level && interval==alerts.interval && mute==alerts.muted)return true;
        try {
            Directory.CreateDirectory(Path.GetDirectoryName(alertPath));
            File.WriteAllLines(alertPath,new[]{level.ToString(),interval.ToString(),mute});
            alerts.level=level;alerts.interval=interval;alerts.muted=mute;
            alerts.started=DateTimeOffset.UtcNow.ToUnixTimeSeconds();
            return true;
        } catch(IOException){return false;}
          catch(UnauthorizedAccessException){return false;}
    }
    void PaintAlerts() {
        Get<Button>("AlertLevel").Content="추천 알림   ·   "+new[]{"끄기","높음만","보통 이상","모든 신뢰도"}[alertLevel];
        Get<Button>("AlertInterval").Content="최소 간격   ·   "+(alertInterval==0?"제한 없음":alertInterval+"분");
        Get<Button>("AlertInterval").IsEnabled=alertLevel!=0;
    }
    [DllImport("shell32.dll")]
    static extern int SHQueryUserNotificationState(out int state);
    static string NotificationState() {
        try {
            if(Object.Equals(Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\PushNotifications","ToastEnabled",null),0))
                return "Windows 알림 꺼짐";
            if(Object.Equals(Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced","EnableBalloonTips",null),0))
                return "풍선 알림 꺼짐";
            int state;
            if(SHQueryUserNotificationState(out state)==0 && state>=1 && state<=7)
                return new[]{"","자리 비움 또는 잠금","다른 작업 중","전체 화면","발표 모드","수신 가능","조용한 시간","앱 실행 중"}[state];
        } catch(EntryPointNotFoundException) {}
          catch(System.Security.SecurityException) {}
          catch(UnauthorizedAccessException) {}
          catch(IOException) {}
        return "상태 미확인";
    }
    readonly System.Collections.Generic.List<string> historyLines=new System.Collections.Generic.List<string>();
    string logPath;
    void PaintHistory() {
        Get<TextBlock>("AlertHealth").Text="Windows · "+NotificationState()+"\n"+
            (historyLines.Count==0?"아직 알림 기록이 없습니다.":historyLines[0]);
        Get<TextBox>("AlertHistory").Text=String.Join("\r\n",historyLines.ToArray());
    }
    void LogAlert(string message) {
        if(disposed)return;
        historyLines.Insert(0,DateTime.Now.ToString("MM-dd HH:mm:ss")+"  "+message);
        if(historyLines.Count>50)historyLines.RemoveRange(50,historyLines.Count-50);
        PaintHistory();
        try {
            Directory.CreateDirectory(Path.GetDirectoryName(logPath));
            File.WriteAllLines(logPath,historyLines.ToArray());
            return;
        } catch(IOException) {}
          catch(UnauthorizedAccessException) {}
        Get<TextBlock>("AlertHealth").Text+="\n기록 저장 실패";
    }
    void SetupHistory() {
        logPath=Path.Combine(Path.GetDirectoryName(alertPath),"tray-alert-history.txt");
        try {
            if(File.Exists(logPath)) {
                foreach(string line in File.ReadLines(logPath)) {
                    if(historyLines.Count>=50)break;
                    historyLines.Add(line);
                }
            }
        } catch(IOException) {}
          catch(UnauthorizedAccessException) {}
        Click("AlertTest",()=>SendAlert("테스트","Windows 추천 알림 테스트","이 테스트는 추천 이력과 알림 간격에 영향을 주지 않습니다."));
        Click("AlertLog",()=>{
            var box=Get<TextBox>("AlertHistory");
            box.Visibility=box.IsVisible?Visibility.Collapsed:Visibility.Visible;
            PaintHistory();
        });
        PaintHistory();
    }
    // Widget mode removes the meter's shell registration. A balloon needs
    // a registered icon until Windows has finished delivering its callbacks.
    Forms.NotifyIcon alertIcon;
    readonly DispatcherTimer alertExpiry=new DispatcherTimer { Interval=TimeSpan.FromSeconds(45) };
    string activeLabel;
    bool alertShown;
    void FinishAlert(bool report) {
        alertExpiry.Stop();
        var sender=alertIcon;
        if(sender==null)return;
        alertIcon=null;
        sender.BalloonTipShown-=OnAlertShown;
        sender.BalloonTipClosed-=OnAlertClosed;
        sender.BalloonTipClicked-=OnAlertClicked;
        if(sender!=icon) {
            var image=sender.Icon;
            sender.Dispose();
            if(image!=null)image.Dispose();
        }
        if(report && !alertShown)LogAlert(activeLabel+" · Windows 표시 신호 미확인");
        alertDetails=null;
    }
    void OnAlertShown(object sender,EventArgs e) {
        if(sender!=alertIcon || alertShown)return;
        alertShown=true;
        LogAlert(activeLabel+" · Windows 표시 신호 수신");
    }
    void OnAlertClosed(object sender,EventArgs e) {
        if(sender==alertIcon)FinishAlert(true);
    }
    void OnAlertClicked(object sender,EventArgs e) {
        if(sender!=alertIcon)return;
        var details=alertDetails;
        OnAlertShown(sender,e);
        FinishAlert(false);
        if(details!=null)MessageBox.Show(details,"추천 당시 설정 · Codex");
    }
    bool SendAlert(string label,string title,string body,string details=null) {
        if(disposed)return false;
        FinishAlert(true);
        string state=NotificationState();
        activeLabel=label;
        alertDetails=details??body;
        alertShown=false;
        try {
            if(icon.Visible)alertIcon=icon;
            else {
                alertIcon=new Forms.NotifyIcon();
                alertIcon.Text="Codex 추천 알림";
                // UpdateMeter replaces and disposes the meter image independently.
                alertIcon.Icon=(System.Drawing.Icon)(icon.Icon??System.Drawing.SystemIcons.Information).Clone();
                alertIcon.Visible=true;
            }
            alertIcon.BalloonTipShown+=OnAlertShown;
            alertIcon.BalloonTipClosed+=OnAlertClosed;
            alertIcon.BalloonTipClicked+=OnAlertClicked;
            alertExpiry.Start();
            string channel=alertIcon==icon?"숫자 아이콘":"알림 전용";
            alertIcon.ShowBalloonTip(6000,"Codex · "+title,body,Forms.ToolTipIcon.Info);
            LogAlert(label+" · 전송 요청 완료 · "+state+" · "+channel);
            return true;
        } catch(InvalidOperationException) {LogAlert(label+" · 실패 · 알림 준비 안 됨");}
          catch(System.ComponentModel.Win32Exception e) {LogAlert(label+" · 실패 · Windows "+e.NativeErrorCode);}
          catch(System.Runtime.InteropServices.ExternalException) {LogAlert(label+" · 실패 · 아이콘 생성 오류");}
          catch(ArgumentException) {LogAlert(label+" · 실패 · 알림 형식 오류");}
        FinishAlert(false);
        return false;
    }
    void ReviewPending(Reply result) {
        if(result.pending==null){NotifyAdvice(result.current);return;}
        foreach(var sample in result.pending)NotifyAdvice(sample);
    }
    void NotifyAdvice(Sample d) {
        var clock=DateTime.Now;
        string title=alerts.Decide(d,DateTimeOffset.UtcNow.ToUnixTimeSeconds(),TodayKey(),QuietAt(options,clock.Hour*60+clock.Minute));
        if(title==null) {
            if(alerts.reason!=null)LogAlert("생략 · "+alerts.reason);
            return;
        }
        string body=d.Requested()+" → "+d.Suggested()+"\n"+d.adviceDetail+" · 신뢰도 "+d.adviceConfidence;
        string details=body+"\n"+d.adviceComparison+"\n"+d.advicePolicy+" 정책 · "+d.adviceStyle+
            "\n\n다음 요청 전에 Codex 입력창에서 직접 변경할 수 있습니다.";
        if(!SendAlert(title,title,body,details))alerts.Failed();
    }
    void UpdateDiagnostics() {
        string last=lastSuccess==default(DateTime)?"기록 없음":lastSuccess.ToLocalTime().ToString("MM-dd HH:mm:ss");
        string issue=lastFailure==default(DateTime)?"기록 없음":
            lastFailure.ToLocalTime().ToString("MM-dd HH:mm:ss")+" · "+failureReason;
        Get<TextBlock>("Health").ToolTip="마지막 조회 성공  "+last+"\n최근 오류  "+issue+
            "\n연속 오류  "+failures+"회 · 조회 프로세스 재시작  "+readerRestarts+"회";
    }
    // Process-local diagnostic summary. Never copy chat IDs or titles to a report.
    sealed class ScreenHistory {
        string lastSid;
        readonly System.Collections.Generic.List<string> entries=new System.Collections.Generic.List<string>();
        public void Observe(Sample sample) {
            if(sample==null || String.IsNullOrEmpty(sample.sid) || sample.sid==lastSid)return;
            var kind=lastSid==null?"시작":"변경";
            lastSid=sample.sid;
            entries.Insert(0,DateTime.Now.ToString("HH:mm:ss")+"  "+kind+" · "+(sample.selectionReason??"근거 미확인"));
            if(entries.Count>5)entries.RemoveAt(5);
        }
        public string Summary() {
            return entries.Count==0?"":"\n\n최근 자동 선택 · 최신순\n"+String.Join("\n",entries);
        }
    }
    readonly ScreenHistory screenHistory=new ScreenHistory();
    string screenHealth="";
    Sample ResolveReading(Reply result) {
        if(result.screenSamples>0)
            screenHealth="\n자동 조회 "+result.screenSamples+"회 · 창 미확인 "+result.screenFallbacks+"회 · 2초 초과 "+result.screenSlow+"회"+
                (String.IsNullOrEmpty(result.screenLatency)?"":"\n"+result.screenLatency)+
                (String.IsNullOrEmpty(result.screenMissSummary)?"":"\n창 미확인 사유  "+result.screenMissSummary);
        delayed=!String.IsNullOrEmpty(result.error);
        if(delayed) {
            failures++;
            failureReason=FailureReason(result.failure);
            lastFailure=DateTime.UtcNow;
            UpdateDiagnostics();
            // Never attribute the previous selection's data to another chat.
            if(readingSelection!=SelectionKey || !Known(reading) ||
               DateTime.UtcNow<lastSuccess || DateTime.UtcNow-lastSuccess>=TimeSpan.FromMinutes(2))return null;
            return reading;
        }
        if(SelectionKey=="@screen" && result.screenSamples>0)screenHistory.Observe(result.current);
        readingSelection=SelectionKey;
        failures=0;
        lastSuccess=DateTime.UtcNow;
        UpdateDiagnostics();
        ReviewPending(result);
        return result.current;
    }
    bool light, modal, updating;
    volatile bool disposed;
    int generation;
    Forms.Screen anchor;

    // Fractional DPI needs native glyphs instead of resampling a bitmap.
    void SetTextDpi(DpiScale dpi) { SetTextDpi(win,dpi); }
    static void SetTextDpi(Window target,DpiScale dpi) {
        if (dpi.DpiScaleX % 1 != 0 || dpi.DpiScaleY % 1 != 0)
            target.Resources.Remove("TextCache");
        else
            target.Resources["TextCache"]=new BitmapCache(2) { EnableClearType=false, SnapsToDevicePixels=true };
    }
    Sample current;
    Reply setting;
    readonly TextBlock[] metrics = new TextBlock[7];

    [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr h, int key, ref int value, int size);
    [DllImport("dwmapi.dll")] static extern int DwmExtendFrameIntoClientArea(IntPtr h, ref Margins margins);
    [DllImport("user32.dll")] static extern bool DestroyIcon(IntPtr icon);
    [StructLayout(LayoutKind.Sequential)] struct Margins { public int Left, Right, Top, Bottom; }
    T Get<T>(string name) where T : class { return (T)win.FindName(name); }
    void Click(string name, Action fn) { WireHover(Get<Button>(name)); Get<Button>(name).Click += delegate { fn(); }; }
    static SolidColorBrush ColorOf(string hex) { return new SolidColorBrush((Color)ColorConverter.ConvertFromString(hex)); }
    static Brush Gradient(string a, string b) { return new LinearGradientBrush(ColorOf(a).Color, ColorOf(b).Color, 28); }
    static string Num(long? n) { return n.HasValue ? n.Value.ToString("N0", CultureInfo.InvariantCulture) : "—"; }
    static string Delta(long? a, long? b) { return a.HasValue && b.HasValue ? Num(Math.Max(0,a.Value-b.Value)) : "—"; }
    static string Ago(string value) {
        DateTimeOffset t;
        if (!DateTimeOffset.TryParse(value, out t)) return "기록 없음";
        var diff = DateTimeOffset.Now - t;
        if (diff.TotalMinutes < 1) return "방금 전";
        if (diff.TotalHours < 1) return (int)diff.TotalMinutes + "분 전";
        if (diff.TotalDays < 1) return (int)diff.TotalHours + "시간 전";
        return t.LocalDateTime.ToString("yyyy.MM.dd HH:mm");
    }
    public Tray(string directory, string runtime, string dashboardPath) {
        dir=directory; python=runtime; dashboard=dashboardPath;
        themeFile=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"ContextNotifier","appearance.txt");
        try { if (File.Exists(themeFile)) theme=File.ReadAllText(themeFile).Trim(); } catch (IOException) {}
        if (theme!="light" && theme!="dark") theme="system";
        win=(Window)System.Windows.Markup.XamlReader.Parse(File.ReadAllText(Path.Combine(dir,"Tray.xaml")));
        int build;
        modern=int.TryParse(Convert.ToString(Registry.GetValue(@"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion","CurrentBuildNumber","0")),out build) && build>=22621;
        win.AllowsTransparency=!modern;
        if(modern) {
            // DWM clips the whole surface and casts the shadow. A second rounded
            // WPF outline would expose the backdrop between the two curves.
            var frame=Get<Border>("SurfaceFrame");
            frame.CornerRadius=new CornerRadius(0);
            frame.BorderThickness=new Thickness(0);
            frame.Padding=new Thickness(1);
        }
        win.SourceInitialized+=delegate { SetTextDpi(VisualTreeHelper.GetDpi(win)); ApplyTheme(); };
        win.DpiChanged+=(s,e)=>{
            SetTextDpi(e.NewDpi);
            // Let WPF apply the suggested window bounds before anchoring again.
            win.Dispatcher.BeginInvoke(DispatcherPriority.Loaded,new Action(delegate {
                if(win.IsVisible) Position();
            }));
        };
        win.Deactivated+=OnDeactivated;
        win.PreviewKeyDown+=(s,e)=>{
            if(Editing && !modal && e.Key==System.Windows.Input.Key.F &&
               System.Windows.Input.Keyboard.Modifiers==System.Windows.Input.ModifierKeys.Control) {
                var search=Get<TextBox>("FindSetting");
                search.Focus();search.SelectAll();search.BringIntoView();e.Handled=true;
                return;
            }
            if(e.Key==System.Windows.Input.Key.Escape && !modal) {
            if(Editing && Get<TextBox>("FindSetting").Text.Length>0)Get<TextBox>("FindSetting").Clear();
            else if(StatsOpen) CloseStats();
            else if(Editing && Get<StackPanel>("ProjectPage").IsVisible && projectDetail!=null)BackToProject();
            else if(Editing) Cancel(); else if(pickerOpen) TogglePicker(); else Hide();
            e.Handled=true;
        }};
        win.Closing+=(s,e)=>{ if(!disposed){e.Cancel=true; if (!modal) Hide();} };
        win.SizeChanged+=delegate { if(win.IsVisible) Position(); };
        string[] labels={"컨텍스트 여유","사전 알림  ·  추정","자동 압축  ·  추정","입력","캐시 입력","출력","추론 출력"};
        for(int i=0;i<labels.Length;i++) {
            var grid=new Grid {Margin=new Thickness(1,5,1,5)};
            var caption=new TextBlock {Text=labels[i]};
            caption.SetResourceReference(TextBlock.ForegroundProperty,"Muted");
            grid.Children.Add(caption);
            metrics[i]=new TextBlock {HorizontalAlignment=HorizontalAlignment.Right,FontWeight=FontWeights.SemiBold};
            grid.Children.Add(metrics[i]);
            Get<StackPanel>(i<3?"Metrics":"Details").Children.Add(grid);
        }
        var note=new TextBlock {Text="캐시·추론은 합계에 다시 더하지 않습니다.",Style=(Style)win.Resources["Quiet"],Margin=new Thickness(0,4,0,2)};
        Get<StackPanel>("Details").Children.Add(note);
        Click("Dismiss",Hide);
        Click("Reload",()=>{if(StatsOpen)LoadStats();else Refresh();});
        InitStats();
        Click("CompactView",ToggleCompact);
        Click("Theme",()=>SetTheme(theme=="system"?"light":theme=="light"?"dark":"system"));
        Click("SelectChat",TogglePicker);
        Click("Expand",Expand);
        SetupSettings();
        Click("Settings",Edit);
        Click("Cancel",Cancel);
        Click("Save",Save);
        ApplyTheme();
        var metadata=new JavaScriptSerializer().Deserialize<System.Collections.Generic.Dictionary<string,object>>(
            File.ReadAllText(Path.Combine(dir,"plugin.json")));
        icon.MouseClick+=(s,e)=>{if(e.Button==Forms.MouseButtons.Left) Show();};
        var menu=new Forms.ContextMenuStrip();
        menu.Items.Add("컨텍스트 상세",null,delegate {Show();});
        SetupAlerts(menu);
        menu.Items.Add("Windows 테마 따르기",null,delegate {SetTheme("system");});
        menu.Items.Add("라이트",null,delegate {SetTheme("light");});
        menu.Items.Add("다크",null,delegate {SetTheme("dark");});
        menu.Items.Add(new Forms.ToolStripSeparator());
        menu.Items.Add("트레이 종료",null,delegate {if(!modal)win.Dispatcher.BeginInvokeShutdown(DispatcherPriority.Normal);});
        icon.ContextMenuStrip=menu;
        trayVersion=metadata["version"].ToString();
        StartMeter(metadata["version"].ToString());
        icon.Visible=true;
        WatchIcon();
        timer.Interval=TimeSpan.FromSeconds(5);
        timer.Tick+=delegate {
            timer.Interval=TimeSpan.FromSeconds(PollSeconds(options.eco,false,SelectionKey=="@screen" && !Editing && !StatsOpen && !pickerOpen));
            if(win.IsVisible && (StatsOpen || Editing || pickerOpen) && !updating && !modal && !DeferSnapshot())
                PollAlerts();
            if (!win.IsVisible || StatsOpen || closing || pickerOpen || updating || modal) return;
            if(Editing) { ProjectTick(); return; }
            if(DeferSnapshot())return;
            if(theme=="system" && light!=IsLight()) ApplyTheme();
            Refresh();
        };
        win.IsVisibleChanged+=delegate {
            if(win.IsVisible) {
                timer.Interval=TimeSpan.FromSeconds(PollSeconds(options.eco,false,SelectionKey=="@screen"));
                timer.Start();
            } else timer.Stop();
        };
        Get<Border>("Track").SizeChanged+=delegate {
            if(current!=null && current.used.HasValue && current.window>0)
                PaintUsage((double)current.used.Value/current.window.Value,true,false);
        };
    }

    bool closing;
    bool Motion { get { return options.motion && win.IsVisible && !closing && SystemParameters.ClientAreaAnimation && !SystemParameters.HighContrast; } }
    static DoubleAnimation Tween(double from,double to,int ms) {
        return new DoubleAnimation(from,to,TimeSpan.FromMilliseconds(ms)) {
            EasingFunction=new QuadraticEase { EasingMode=EasingMode.EaseOut },
            FillBehavior=FillBehavior.Stop
        };
    }
    void WireHover(Button button) {
        Action update=delegate {
            var layer=button.Template.FindName("Highlight",button) as Border;
            if(layer==null)return;
            double start=layer.Opacity;
            double end=button.IsMouseOver || button.IsKeyboardFocused ? 1 : 0;
            layer.Opacity=end;
            layer.BeginAnimation(UIElement.OpacityProperty,Motion?Tween(start,end,120):null);
        };
        button.MouseEnter+=delegate { update(); };
        button.MouseLeave+=delegate { update(); };
        button.IsKeyboardFocusedChanged+=delegate { update(); };
    }

    static ColorAnimation Tint(Color from,Color to,int ms) {
        return new ColorAnimation(from,to,TimeSpan.FromMilliseconds(ms)) { FillBehavior=FillBehavior.Stop };
    }
    static Brush Blend(Brush old,Brush next,int ms) {
        var a=old as SolidColorBrush;
        var b=next as SolidColorBrush;
        if(a!=null && b!=null && a.Color!=b.Color)
            b.BeginAnimation(SolidColorBrush.ColorProperty,Tint(a.Color,b.Color,ms));
        var g=old as LinearGradientBrush;
        var h=next as LinearGradientBrush;
        if(g!=null && h!=null) {
            for(int i=0;i<h.GradientStops.Count;i++) {
                var stop=h.GradientStops[i];
                var from=g.GradientStops[i].Color;
                if(from!=stop.Color)stop.BeginAnimation(GradientStop.ColorProperty,Tint(from,stop.Color,ms));
            }
        }
        return next;
    }

    static readonly DependencyProperty PercentValue=DependencyProperty.RegisterAttached(
        "PercentValue",typeof(double),typeof(Tray),new PropertyMetadata(-1.0,(d,e)=>{
            double value=(double)e.NewValue;
            ((TextBlock)d).Text=value<0?"—":value.ToString("0.0",CultureInfo.InvariantCulture)+"%";
        }));
    static void AnimateValue(UIElement element,DependencyProperty property,double from,double to,int ms,bool move) {
        DoubleAnimation animation=null;
        if(move && from!=to) {
            animation=Tween(from,to,ms);
            animation.Completed+=delegate { element.BeginAnimation(property,null); };
        }
        element.BeginAnimation(property,animation);
    }
    void PaintUsage(double ratio,bool valid,bool animate) {
        var percent=Get<TextBlock>("Percent");
        var fill=Get<Border>("Fill");
        double start=(double)percent.GetValue(PercentValue);
        double end=valid?100*ratio:-1;
        double width=Get<Border>("Track").ActualWidth*Math.Max(0,Math.Min(1,ratio));
        double previous=fill.Width;
        percent.SetValue(PercentValue,end);
        fill.Width=width;
        bool move=animate && Motion && valid && start>=0;
        AnimateValue(percent,PercentValue,start,end,400,move);
        AnimateValue(fill,FrameworkElement.WidthProperty,previous,width,450,move);
    }

    void Present(Sample next) {
        bool switched=current!=null && next!=null && current.sid!=next.sid;
        bool changed=current==null || next==null || current.used!=next.used || current.window!=next.window;
        current=next;
        UpdateMeter(next);
        if(analysisOpen)LoadGraph(next);
        if(switched && Motion)
            Get<StackPanel>("Overview").BeginAnimation(UIElement.OpacityProperty,Tween(.2,1,200));
        Paint(current,!switched && changed,switched || changed);
    }

    bool IsLight() {
        return theme=="light" || (theme=="system" && Convert.ToInt32(Registry.GetValue(
            @"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize","AppsUseLightTheme",1))!=0);
    }
    void SetTheme(string value) {
        theme=value; ApplyTheme(); Appearance();
        try {
            Directory.CreateDirectory(Path.GetDirectoryName(themeFile));
            File.WriteAllText(themeFile,theme);
        } catch(Exception) {Notice("테마를 이번 실행에만 적용했습니다.");}
    }
    void ApplyTheme() {
        bool wasLight=light;
        light=IsLight();
        var r=win.Resources;
        var handle=new WindowInteropHelper(win).Handle;
        bool glass=false;
        if (modern && handle!=IntPtr.Zero) {
            int dark=light?0:1, corner=2, acrylic=3;
            DwmSetWindowAttribute(handle,20,ref dark,4);
            DwmSetWindowAttribute(handle,33,ref corner,4);
            // DWMWA_BORDER_COLOR: keep the system default in high contrast.
            int borderColor=SystemParameters.HighContrast ? -1 : -2;
            DwmSetWindowAttribute(handle,34,ref borderColor,4);
            var margin=new Margins {Left=-1,Top=-1,Right=-1,Bottom=-1};
            glass=!SystemParameters.HighContrast && DwmExtendFrameIntoClientArea(handle,ref margin)==0 &&
                DwmSetWindowAttribute(handle,38,ref acrylic,4)==0;
            if(glass) HwndSource.FromHwnd(handle).CompositionTarget.BackgroundColor=Colors.Transparent;
        }
        Action<string,Brush> set=(key,brush)=>{
            r[key]=wasLight!=light && Motion ? Blend(r[key] as Brush,brush,250) : brush;
        };
        set("Back",light?Gradient(glass?"#E1F2F8FF":"#F2F8FF",glass?"#EAF6F8FC":"#F6F8FC"):
                        Gradient(glass?"#E018273B":"#18273B",glass?"#EB101927":"#101927"));
        set("Ink",ColorOf(light?"#11223C":"#F2F7FF"));
        set("Muted",ColorOf(light?"#394F68":"#C3D3E8"));
        for(int i=-1;i<=3;i++)set("ProjectLevel"+i,ColorOf(Tint(i,light)));
        set("SelectedInk",ColorOf(light?"#FFFFFF":"#10203A"));
        set("Accent",ColorOf(light?"#095BBB":"#8DC4FF"));
        set("Line",ColorOf(light?"#211C477F":"#30DAEEFF"));
        set("Edge",ColorOf(light?"#22234673":"#24DEF0FF"));
        set("Card",ColorOf(light?"#EBFFFFFF":"#18C9DCFF"));
        set("Hover",ColorOf(light?"#CCDFF9":"#354E70"));
        set("Track",ColorOf(light?"#221F5C97":"#35C6DFFF"));
        set("Hero",light?Gradient("#E3EFFF","#D8F5EE"):Gradient("#203958","#103D43"));
        set("Tile",ColorOf(light?"#C8FFFFFF":"#60101D2E"));
        set("Badge",ColorOf(light?"#D6E9FF":"#274263"));
        set("Mint",ColorOf(light?"#00685E":"#83EAD2"));
        var button=Get<Button>("Theme");
        button.Content=theme=="system"?"\uE7F4":light?"\uE706":"\uE708";
        button.ToolTip="테마 변경 · "+(theme=="system"?"시스템":light?"라이트":"다크");
        Paint(current,false,false);
    }

    bool Editing { get {return Get<StackPanel>("Editor").Visibility==Visibility.Visible;} }
    bool pickerOpen;
    void Position() {
        var screen=anchor.WorkingArea;
        var source=PresentationSource.FromVisual(win);
        if(source==null)return;
        var transform=source.CompositionTarget.TransformFromDevice;
        var top=transform.Transform(new Point(screen.Left,screen.Top));
        var end=transform.Transform(new Point(screen.Right,screen.Bottom));
        win.MaxHeight=Math.Max(200,end.Y-top.Y-24);
        win.Left=Math.Max(top.X,end.X-win.Width-12);
        win.Top=Math.Max(top.Y,end.Y-win.ActualHeight-12);
    }
    void Show() {
        EndHover();
        if(modal)return;
        bool entering=!win.IsVisible || closing;
        closing=false;
        var frame=Get<Border>("SurfaceFrame");
        frame.BeginAnimation(UIElement.OpacityProperty,null);
        anchor=Forms.Screen.FromPoint(Forms.Cursor.Position);
        win.Show(); win.Activate(); win.UpdateLayout(); Position();
        if(entering && Motion) {
            frame.BeginAnimation(UIElement.OpacityProperty,Tween(.15,1,200));
            var shift=new TranslateTransform();
            frame.Child.RenderTransform=shift;
            shift.BeginAnimation(TranslateTransform.YProperty,Tween(7,0,200));
        }
        if(!Editing) Refresh();
    }
    void OnDeactivated(object sender,EventArgs args) { if(!modal && !Editing && !StatsOpen) Hide(); }
    void Hide() {
        if(modal || closing || !win.IsVisible)return;
        if(!Motion) { FinishHide(); return; }
        closing=true;
        var frame=Get<Border>("SurfaceFrame");
        var fade=Tween(frame.Opacity,0,150);
        fade.Completed+=delegate { if(closing)FinishHide(); };
        frame.BeginAnimation(UIElement.OpacityProperty,fade);
    }
    void FinishHide() {
        closing=false;
        win.Hide();
        if(StatsOpen)CloseStats();
        Get<TextBlock>("Percent").BeginAnimation(PercentValue,null);
        Get<Border>("Fill").BeginAnimation(FrameworkElement.WidthProperty,null);
        SetPicker(false,false);
        Get<Button>("OpenStats").Visibility=Visibility.Visible;
        Get<StackPanel>("Editor").Visibility=Visibility.Collapsed;
        Get<StackPanel>("Overview").Visibility=Visibility.Visible;
        ShowPage("컨텍스트");
        setting=null;
    }
    bool detailsOpen;
    void Expand() {
        detailsOpen=!detailsOpen;
        Get<TextBlock>("ExpandLabel").Text=detailsOpen?"실측 내역 접기":"실측 내역 보기";
        Reveal(Get<Border>("DetailsClip"),"Chevron",detailsOpen,180,false,Motion);
    }
    void TogglePicker() { SetPicker(!pickerOpen,Motion); }
    void SetPicker(bool open,bool animate) {
        pickerOpen=open;
        Reveal(Get<Border>("Picker"),"PickerChevron",open,open?200:150,true,animate);
    }

    // Clip the viewport instead of scaling text. Reverse from the displayed frame.
    void Reveal(Border clip,string glyph,bool open,int ms,bool fade,bool animate) {
        var arrow=(RotateTransform)Get<TextBlock>(glyph).RenderTransform;
        bool visible=clip.Visibility==Visibility.Visible;
        double height=visible?clip.ActualHeight:0;
        double alpha=visible?clip.Opacity:0;
        double angle=arrow.Angle;
        clip.BeginAnimation(FrameworkElement.HeightProperty,null);
        clip.BeginAnimation(UIElement.OpacityProperty,null);
        arrow.BeginAnimation(RotateTransform.AngleProperty,null);
        arrow.Angle=open?180:0;
        clip.IsHitTestVisible=open;
        clip.Visibility=open || animate?Visibility.Visible:Visibility.Collapsed;
        if(!animate)return;

        var child=(FrameworkElement)clip.Child;
        child.Measure(new Size(((FrameworkElement)clip.Parent).ActualWidth,double.PositiveInfinity));
        var slide=Tween(height,open?child.DesiredSize.Height:0,ms);
        slide.FillBehavior=FillBehavior.HoldEnd;
        slide.Completed+=delegate {
            if(!open)clip.Visibility=Visibility.Collapsed;
            clip.BeginAnimation(FrameworkElement.HeightProperty,null);
        };
        clip.BeginAnimation(FrameworkElement.HeightProperty,slide);
        arrow.BeginAnimation(RotateTransform.AngleProperty,Tween(angle,arrow.Angle,ms));
        if(fade)clip.BeginAnimation(UIElement.OpacityProperty,Tween(alpha,open?1:0,ms));
    }
    void Notice(string message) {
        var n=Get<TextBlock>("Notice");
        n.Text=message;
        n.Visibility=string.IsNullOrEmpty(message)?Visibility.Collapsed:Visibility.Visible;
    }

    // Keep a single read-only child for periodic snapshots, never a DB connection.
    readonly object pipeLock=new object();
    Process reader;
    void CloseReader() {
        if(reader==null)return;
        try {
            try { reader.StandardInput.Close(); } catch(IOException) {}
            if(!reader.WaitForExit(400))reader.Kill();
        } catch(InvalidOperationException) {}
          catch(System.ComponentModel.Win32Exception) {}
        finally { reader.Dispose(); reader=null; }
    }
    Reply Snapshot(string sid) {
        // Only retry a broken read pipe. Never replay settings changes or an 8s timeout.
        try { return ReadOnce(sid); }
        catch(IOException) { return ReadOnce(sid); }
        catch(ObjectDisposedException) {
            if(disposed)throw;
            return ReadOnce(sid);
        }
    }
    Reply ReadOnce(string sid) {
        lock(pipeLock) {
            if(disposed)throw new ObjectDisposedException("Tray");
            try {
                if(reader==null || reader.HasExited) {
                    CloseReader();
                    string script=Path.Combine(dir,"snapshot.py");
                    reader=Process.Start(new ProcessStartInfo(python,"-I -B \""+script+"\" \""+dashboard+"\" --tray-sync") {
                        UseShellExecute=false, CreateNoWindow=true, RedirectStandardInput=true,
                        RedirectStandardOutput=true, WorkingDirectory=Path.GetTempPath()
                    });
                    if(readerStarted)Interlocked.Increment(ref readerRestarts);
                    readerStarted=true;
                }
                reader.StandardInput.WriteLine(sid);
                reader.StandardInput.Flush();
                var line=reader.StandardOutput.ReadLineAsync();
                if(!line.Wait(8000))throw new TimeoutException();
                if(line.Result==null)throw new EndOfStreamException();
                var reply=new JavaScriptSerializer().Deserialize<Reply>(line.Result);
                if(reply==null || (reply.error==null && reply.choices==null))
                    throw new InvalidDataException("Invalid snapshot");
                return reply;
            } catch { CloseReader(); throw; }
            finally { if(disposed)CloseReader(); }
        }
    }
    Reply Ask(string args,bool history=false) {
        if(!history && args.StartsWith("snapshot ",StringComparison.Ordinal))
            return Snapshot(args.Substring(9));
        string script=history?"\""+Path.Combine(dir,"history.py")+"\" ":"";
        var start=new ProcessStartInfo(python,"-I -B "+script+"\""+dashboard+"\" "+args) {
            UseShellExecute=false, CreateNoWindow=true, RedirectStandardOutput=true, WorkingDirectory=Path.GetTempPath()
        };
        using(var p=Process.Start(start)) {
            var output=p.StandardOutput.ReadToEndAsync();
            if(!p.WaitForExit(8000)){ p.Kill(); throw new TimeoutException(); }
            if(p.ExitCode!=0)throw new IOException();
            return new JavaScriptSerializer().Deserialize<Reply>(output.Result);
        }
    }
    void Request(string args,Action<Reply> done,object input=null) {
        int version=++generation;
        updating=true;
        Task.Run(()=>args.StartsWith("snapshot ")?Ask(args):Bridge(args,input)).ContinueWith(t=>{
            var cause=t.IsFaulted?t.Exception.GetBaseException():null;
            Reply result=cause==null?t.Result:new Reply {
                error="조회 실패 · Python 및 Codex 설치를 확인하세요.",
                failure=cause is TimeoutException?"timeout":cause is InvalidDataException?"format":"worker"
            };
            if (!disposed) win.Dispatcher.BeginInvoke(new Action(()=>{
                if(version!=generation || disposed)return;
                updating=false;
                done(result);
            }));
        });
    }
    bool polling;
    void PollAlerts() {
        if(polling || disposed)return;
        polling=true;
        string key=SelectionKey;
        Task.Run(()=>Snapshot(key)).ContinueWith(task=>{
            var failure=task.Exception;
            var reply=failure==null?task.Result:null;
            if(failure!=null)Debug.WriteLine(failure.GetBaseException().GetType().Name);
            if(!disposed)win.Dispatcher.BeginInvoke(new Action(()=>{
                polling=false;
                if(!disposed && reply!=null && reply.error==null)ReviewPending(reply);
            }));
        });
    }
    void Refresh() {
        if(Editing || modal || StatsOpen)return;
        Get<Button>("Reload").IsEnabled=false;
        Request("snapshot "+SelectionKey,r=>{
            Get<Button>("Reload").IsEnabled=true;
            if(Editing)return;
            var next=ResolveReading(r);
            if(delayed) {
                Present(next);
                Notice(failureReason+(next==null?" · 자동으로 다시 시도합니다.":
                    " · 마지막으로 확인한 수치입니다."));
                return;
            }
            var choices=Get<StackPanel>("Options").Children;
            choices.Clear();
            AddChoice("@screen","현재 화면 자동 선택");
            AddChoice("","최근 입력 자동 선택");
            if(r.choices!=null)foreach(var c in r.choices)AddChoice(c[0],c[1]);
            Present(next);
            Notice(r.error??(r.navigating?"채팅 전환 중입니다. 화면을 다시 확인합니다.":r.missing?"선택한 채팅이 목록에 없습니다. 다른 채팅을 선택하세요.":
                current==null?"훅을 신뢰한 뒤 확인할 채팅에서 한 번 대화하세요.":
                !current.used.HasValue?"최근 측정값이 없습니다. 다음 응답 후 다시 확인하세요.":""));
        });
    }
    void AddChoice(string id,string title) {
        var item=new Button {Content=new TextBlock {Text=title,TextTrimming=TextTrimming.CharacterEllipsis},
            HorizontalContentAlignment=HorizontalAlignment.Stretch,Padding=new Thickness(9,8,9,8)};
        WireHover(item);
        if(id==SelectionKey)item.SetResourceReference(Control.ForegroundProperty,"Accent");
        item.Click+=delegate {
            recentOnly=id=="";
            selected=recentOnly || id=="@screen"?null:id;
            SetPicker(false,Motion);
            Refresh();
        };
        Get<StackPanel>("Options").Children.Add(item);
    }
    void Paint(Sample data,bool animate,bool updateUsage) {
        Sample d=data??new Sample();
        Usage u=d.usage??new Usage();
        var title=Get<TextBlock>("TitleText");
        title.Text=d.title??"채팅 선택";
        title.ToolTip=d.title;
        Get<StackPanel>("AdvicePanel").Visibility=String.IsNullOrEmpty(d.advice)?Visibility.Collapsed:Visibility.Visible;
        Get<TextBlock>("RequestSetting").Text=d.Requested();
        Get<TextBlock>("Advice").Text=d.Suggested();
        Get<TextBlock>("AdviceHeading").Text=String.IsNullOrEmpty(d.advicePolicy)?"추천 설정":"추천 · "+d.advicePolicy+" 정책";
        var comparison=Get<TextBlock>("AdviceComparison");
        comparison.Text=d.adviceComparison;
        comparison.Visibility=String.IsNullOrEmpty(d.adviceComparison)?Visibility.Collapsed:Visibility.Visible;
        Get<TextBlock>("AdviceDetail").Text=String.IsNullOrEmpty(d.adviceDetail)?"":"추천 근거  "+d.adviceDetail+(String.IsNullOrEmpty(d.advicePolicy)?"":" · "+d.advicePolicy+" 정책")+(String.IsNullOrEmpty(d.adviceStyle)?"":" · "+d.adviceStyle);
        if(explanationKey!=null && (delayed || explanationKey!=ExplanationKey(d)))HideExplanation();
        PaintPersonal(d);
        var confidence=Get<TextBlock>("Confidence");
        confidence.Text=String.IsNullOrEmpty(d.adviceConfidence)?"":"신뢰도 "+d.adviceConfidence;
        confidence.ToolTip=String.IsNullOrEmpty(d.personalEvidence)?"요청 단서의 명확성을 반영한 등급입니다.":d.personalEvidence;
        confidence.Visibility=confidence.Text==""?Visibility.Collapsed:Visibility.Visible;
        Get<TextBlock>("Mode").Text=SelectionLabel(d);
        Get<Button>("SelectChat").ToolTip=selected!=null?"직접 선택한 채팅입니다.":
            recentOnly?"마지막으로 메시지를 보낸 채팅입니다.":
            d.inputPreferred?"입력 후 30초 동안 메시지를 보낸 대화를 유지합니다. 바로 전환하려면 대화를 직접 선택하세요.":
            d.windowMatched?"Codex 본문 제목 또는 사이드바 선택을 같은 계정의 대화와 대조했습니다.":
            d.screenMatched?"창 선택을 확인하지 못해 Codex의 마지막 로컬 채팅 기록을 사용합니다.":
            "현재 화면을 확인할 수 없어 최근 입력을 표시합니다. 화면 감지는 계속됩니다.";
        bool valid=d.used.HasValue && d.window>0;
        double ratio=valid?(double)d.used.Value/d.window.Value:0;
        int level=Level(d);
        bool warn=level==2, attention=level==1 || level==3;
        var status=Get<TextBlock>("Health");
        status.Text=delayed?"조회 지연":!valid?"측정 대기":warn?"압축 임박":level==3?"경고":attention?"주의":"여유";
        var color=ColorOf(delayed?(light?"#984B00":"#FFCA81"):warn?(light?"#AC243A":"#FF99A6"):attention?(light?"#984B00":"#FFCA81"):(light?"#006A60":"#79E8CE"));
        status.Foreground=Motion?Blend(status.Foreground,color,updateUsage?300:250):color;
        Get<TextBlock>("Size").Text=Num(d.used)+" / "+Num(d.window);
        var fill=Get<Border>("Fill");
        var gradient=warn?Gradient("#F0826D","#EC365D"):attention?Gradient("#F39B32","#D46A10"):Gradient("#2977F4","#14B69D");
        fill.Background=Motion?Blend(fill.Background,gradient,300):gradient;
        if(updateUsage) PaintUsage(ratio,valid,animate);
        Get<TextBlock>("LeftCount").Text=Delta(d.limit,d.used);
        var scale=Get<Grid>("LimitScale");
        bool hasLimit=valid && d.limit>0 && d.limit<=d.window;
        scale.Visibility=hasLimit?Visibility.Visible:Visibility.Collapsed;
        string caption="압축까지 남은 토큰";
        if(hasLimit) {
            double fraction=(double)d.limit.Value/d.window.Value;
            scale.ColumnDefinitions[0].Width=new GridLength(fraction,GridUnitType.Star);
            scale.ColumnDefinitions[1].Width=new GridLength(1-fraction,GridUnitType.Star);
            scale.ToolTip="예상 압축 기준  "+Num(d.limit)+" 토큰";
            caption+="  ·  기준 "+(fraction*100).ToString("0.#")+"%";
        }
        Get<TextBlock>("RemainingCaption").Text=caption;
        string[] fields={Delta(d.window,d.used),Num(d.warning),Num(d.limit),Num(u.input_tokens),Num(u.cached_input_tokens),Num(u.output_tokens),Num(u.reasoning_output_tokens)};
        for(int i=0;i<fields.Length;i++)metrics[i].Text=fields[i];
        var measured=Get<TextBlock>("Updated");
        measured.Text="측정  "+Ago(d.time);
        measured.ToolTip=d.time;
        var last=Get<TextBlock>("Compacted");
        last.Text="최근 압축  "+Ago(d.compact);
        last.ToolTip=d.compact;

    }
    static long MaxCompactSetting(long window) {
        return window<10000 ? 0 : Math.Max(400000L,window);
    }
    void ShowPage(string title) {
        Get<TextBlock>("PageTitle").Text=title;
        Get<ScrollViewer>("PageScroll").ScrollToTop();
    }
    void ToggleCompact() {
        bool compact=Get<StackPanel>("DashboardDetails").Visibility==Visibility.Visible;
        var visibility=compact?Visibility.Collapsed:Visibility.Visible;
        Get<StackPanel>("DashboardDetails").Visibility=visibility;
        Get<StackPanel>("AdviceExtras").Visibility=visibility;
        var button=Get<Button>("CompactView");
        button.Content=compact?"상세 보기":"간편 보기";
        button.ToolTip=compact?"추천 근거와 사용량 내역 표시":"사용률과 추천만 표시";
        Get<ScrollViewer>("PageScroll").ScrollToTop();
    }
    void Edit() { OpenEditor(false); }
    void OpenEditor(bool notes) {
        HideExplanation();
        string sourceSid=current==null?null:current.sid;
        if(updating){++generation;updating=false;}
        Get<Button>("OpenStats").Visibility=Visibility.Collapsed;
        ShowPage("설정");
        Page("General");
        long window=current==null || delayed?0:current.window??0;
        Get<Border>("Limits").IsEnabled=window>=10000;
        SetPicker(false,false);
        Get<StackPanel>("Overview").Visibility=Visibility.Collapsed;
        Get<StackPanel>("Editor").Visibility=Visibility.Visible;
        Get<Button>("Reload").IsEnabled=false;
        Get<Button>("Save").IsEnabled=false;
        Get<TextBlock>("Range").Text=window<10000?"사용량 측정 후 변경할 수 있습니다.":"자동 또는 10,000 ~ "+Num(MaxCompactSetting(window))+"\n현재 컨텍스트 "+Num(window)+"토큰 · 모델에 따라 더 일찍 압축될 수 있습니다.";
        var field=Get<TextBox>("Amount");
        field.Text="";
        var presets=Get<WrapPanel>("Presets").Children;
        presets.Clear();
        foreach(int amount in new[]{0,100000,150000,200000,300000,400000}) {
            if(amount>MaxCompactSetting(window))continue;
            string text=amount==0?"자동":amount.ToString();
            var b=new Button {Content=amount==0?"자동":(amount/10000)+"만", Margin=new Thickness(0,2,5,2)};
            WireHover(b);
            b.SetResourceReference(Control.BackgroundProperty,"Card");
            b.Click+=delegate {field.Text=text;};
            presets.Add(b);
        }
        Notice("");
        Request("settings",r=>{
            if(!Editing)return;
            if(r.error!=null){Notice(r.error);return;}
            setting=r;
            LoadOptions(r);
            field.Text=r.value.HasValue?r.value.Value.ToString():"자동";
            Get<Button>("Save").IsEnabled=true;
            if(notes && sourceSid!=null && current!=null && current.sid==sourceSid) {
                Page("Chats");
                noteScope="chat";
                Get<TextBox>("NoteQuery").Text=noteQuery="";
                LoadChats("Notes",null);
            }
        },new {sid=sourceSid});
    }
    void Cancel() {
        setting=null;
        Get<Button>("OpenStats").Visibility=Visibility.Visible;
        Get<StackPanel>("Editor").Visibility=Visibility.Collapsed;
        Get<StackPanel>("Overview").Visibility=Visibility.Visible;
        ShowPage("컨텍스트");
        Refresh();
    }
    void Save() {
        if(setting==null || updating || modal)return;
        long count=0;
        string val=Get<TextBox>("Amount").Text.Trim();
        bool change=val!=(setting.value.HasValue?setting.value.Value.ToString():"자동");
        if(change && val!="자동" && (!long.TryParse(val,NumberStyles.None,CultureInfo.InvariantCulture,out count)||count<10000||count>MaxCompactSetting(current==null || delayed ? 0 : current.window??0))) {
            Notice("범위 안의 숫자만 입력하거나 자동을 선택하세요.");return;
        }
        if(!ValidateOptions())return;
        if(change) {
        string before=setting.value.HasValue?Num(setting.value):"자동";
        modal=true;
        var confirm=MessageBox.Show(win,"사용자 기본값을 변경할까요?\n\n"+before+"   →   "+val+
           (current!=null && count>current.window ? "\n현재 컨텍스트 크기를 넘는 값입니다. 모델 한도는 늘어나지 않습니다." : "")+
           "\n\n다른 프로젝트에도 영향을 줄 수 있습니다.\n새 채팅에서 적용 여부를 확인하세요.",
           "압축 기준 변경", MessageBoxButton.YesNo,MessageBoxImage.Question,MessageBoxResult.No);
        modal=false;
        if(confirm!=MessageBoxResult.Yes)return;
        }
        modal=true;
        Get<Button>("Save").IsEnabled=false;
        Get<Button>("Cancel").IsEnabled=false;
        var input=new {sid=setting.sid,profiles=setting.profiles,ruleRevision=setting.ruleRevision,options=setting.options,optionsRevision=setting.optionsRevision,revision=setting.revision,
                       amount=val=="자동"?"auto":val,changeLimit=change,window=current==null?0:current.window};
        Request("save",r=>{
            modal=false;
            Get<Button>("Cancel").IsEnabled=true;
            Get<Button>("Save").IsEnabled=true;
            if(!r.saved){Notice(r.error??"저장하지 못했습니다. 설정을 다시 열어 주세요.");return;}
            options=r.options;
            if(r.supportsAdvice || setting.supportsAdvice) {
                if(!StoreAlerts(alertLevel,alertInterval,alerts.muted)) {
                    Notice("기본 설정은 저장했지만 추천 알림 설정을 저장하지 못했습니다.");return;
                }
            }
            if(widget!=null){ ResetPlacement(); LocateWidget(); if(options.automatic)Check(true); }
            Cancel();
        },input);
    }
    public void Dispose() {
        disposed=true;
        if(Monitor.TryEnter(pipeLock)) {
            try { CloseReader(); } finally { Monitor.Exit(pipeLock); }
        }
        checks.Stop();
        timer.Stop();
        hover.Stop();
        background.Stop();
        placement.Stop();
        FinishAlert(false);
        if(widget!=null)widget.Close();
        if(widgetPreview!=null)widgetPreview.Close();
        mini.Close();
        icon.Visible=false;
        icon.ContextMenuStrip.Dispose();
        icon.Icon.Dispose();
        icon.Dispose();
        win.Close();
    }
    void ExitForUpdate() {
        // Never discard an open settings form or interrupt a modal operation.
        if(disposed || modal || Editing || win.Dispatcher.HasShutdownStarted)return;
        win.Dispatcher.BeginInvokeShutdown(DispatcherPriority.Normal);
    }
    [STAThread]
    public static void Main(string[] args) {
        try { Run(args[0],args[1],args[2],Array.IndexOf(args,"--background")>=0,Array.IndexOf(args,"--first")>=0); }
        catch(Exception error) {
            Environment.ExitCode=1;
            if(String.IsNullOrEmpty(Environment.GetEnvironmentVariable("CONTEXT_NOTIFIER_READY")))
                MessageBox.Show(error.GetBaseException().Message,"컨텍스트 알림 실행 오류");
        }
    }
    public static void Run(string dir,string python,string dashboard,bool hidden=false,bool first=false) {
        bool owner;
        using(var signal=new EventWaitHandle(false,EventResetMode.AutoReset,@"Local\ContextNotifier.WPF.Open",out owner)) {
            if(!owner){signal.Set();return;}
            using(var stop=new EventWaitHandle(false,EventResetMode.AutoReset,
                @"Local\ContextNotifier.WPF.Stop."+Process.GetCurrentProcess().Id))
            using(var tray=new Tray(dir,python,dashboard)) {
                var waiter=ThreadPool.RegisterWaitForSingleObject(signal,(s,b)=>tray.win.Dispatcher.BeginInvoke(new Action(tray.Show)),null,-1,false);
                var shutdown=ThreadPool.RegisterWaitForSingleObject(stop,(s,b)=>
                    tray.win.Dispatcher.BeginInvoke(new Action(tray.ExitForUpdate)),null,-1,false);
                try {
                    tray.Boot(first);
                    if(!hidden)tray.Show();
                    var ready=Environment.GetEnvironmentVariable("CONTEXT_NOTIFIER_READY");
                    if(!String.IsNullOrEmpty(ready))
                        tray.win.Dispatcher.BeginInvoke(DispatcherPriority.ApplicationIdle,
                            new Action(()=>System.IO.File.WriteAllText(ready,tray.trayVersion)));
                    Dispatcher.Run();
                }
                finally { shutdown.Unregister(null); waiter.Unregister(null); }
            }
        }
    }
 }
}
