using System;
using System.Diagnostics;
using System.IO;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;

namespace ContextNotifier {
 public sealed class Preferences {
    public bool motion=true, widget=true, automatic=true, warning=true, completion=true, archive=true, startup, anomaly;
    public int percent=90, days=30;
 }
 public sealed partial class Reply {
    public NotificationRule[] profiles;
    public string launchState;
    public string sid, ruleRevision, project;
    public Preferences options;
    public bool supportsWatch;
    public string optionsRevision, core, latestCore, latestTray, sha;
    public bool supportsOptions, coreNew, trayNew;
 }
 public partial class Tray {
    readonly DispatcherTimer checks=new DispatcherTimer();
    Preferences options=new Preferences();
    Reply release;
    string trayVersion;
    bool checking;

    Reply Bridge(string action,object input=null) {
        bool versions=action=="auto" || action=="manual";
        var script=Path.Combine(dir,versions?"updates.py":"manager.py");
        string args=versions?action+" \""+dashboard+"\"":"\""+dashboard+"\" "+action;
        var start=new ProcessStartInfo(python,"-I -B \""+script+"\" "+args) {
            UseShellExecute=false, CreateNoWindow=true, RedirectStandardOutput=true,
            RedirectStandardInput=true, WorkingDirectory=Path.GetTempPath()
        };
        var json=new JavaScriptSerializer();
        using(var p=Process.Start(start)) {
            var output=p.StandardOutput.ReadToEndAsync();
            if(!versions) {
                var bytes=System.Text.Encoding.UTF8.GetBytes(json.Serialize(input??new object()));
                p.StandardInput.BaseStream.Write(bytes,0,bytes.Length);
            }
            p.StandardInput.Close();
            if(!p.WaitForExit(versions?27000:action=="statistics"?60000:8000)){p.Kill();throw new TimeoutException();}
            if(p.ExitCode!=0)throw new IOException();
            return json.Deserialize<Reply>(output.Result);
        }
    }
    void Boot(bool first) {
        try { options=Bridge("boot",new { first=first }).options ?? new Preferences {automatic=false}; }
        catch(Exception){options.automatic=false;}
        InitWidget();
        RegisterMenuOnce();
        checks.Interval=TimeSpan.FromHours(1);
        checks.Tick+=delegate {if(options.automatic)Check(true);};
        checks.Start();
        if(options.automatic)Check(true);
    }
    void Check(bool auto) {
        if(checking)return;
        checking=true;
        ShowVersions();
        Task.Run(()=>Bridge(auto?"auto":"manual")).ContinueWith(t=>{
            var result=t.IsFaulted?new Reply {error="확인 실패 · 다시 시도하세요."}:t.Result;
            if(t.IsFaulted)GC.KeepAlive(t.Exception);
            if(!disposed)win.Dispatcher.BeginInvoke(new Action(()=>{
                checking=false;
                release=result;
                ShowVersions();
            }));
        });
    }
    void ShowVersions() {
        bool core=release!=null && release.coreNew, tray=release!=null && release.trayNew;
        bool ok=release!=null && release.error==null;
        Get<TextBlock>("SettingsLabel").Text=core || tray?"설정 · 새 버전":"설정";
        Get<TextBlock>("Versions").Text="본체    "+(setting==null?"—":setting.core)+(ok?"    /    최신 "+release.latestCore:"")+
            "\n실행 트레이    "+trayVersion+(ok?"    /    최신 "+release.latestTray:"")+
            (setting!=null && setting.core!="0.13.1"?"\n권장 본체 0.13.1 · 조합 확인 필요":"");
        Get<TextBlock>("Result").Text=checking?"버전 확인 중…":release==null?"아직 확인하지 않았습니다.":
            release.error??(core || tray?"새 버전이 있습니다.":"사용 가능한 업데이트가 없습니다.");
        Get<Button>("CheckNow").IsEnabled=!checking;
        Get<Button>("InstallAll").Visibility=core && tray && !checking?Visibility.Visible:Visibility.Collapsed;
        Get<Button>("InstallCore").Visibility=core && !checking?Visibility.Visible:Visibility.Collapsed;
        Get<Button>("InstallTray").Visibility=tray && !checking?Visibility.Visible:Visibility.Collapsed;
    }
    void Install(string scope) {
        if(modal || checking || release==null || !System.Text.RegularExpressions.Regex.IsMatch(release.sha??"",@"\A[a-f0-9]{40}\z"))return;
        try {
            var start=new ProcessStartInfo(python,"-I -B \""+Path.Combine(dir,"updates.py")+"\" install "+
                scope+" "+release.sha+" "+Process.GetCurrentProcess().Id) {
                UseShellExecute=false, CreateNoWindow=true, WorkingDirectory=Path.GetTempPath()
            };
            Process.Start(start).Dispose();
            win.Dispatcher.BeginInvokeShutdown(DispatcherPriority.Normal);
        } catch(Exception){ Notice("업데이트를 시작하지 못했습니다. Python 설치를 확인하세요."); }
    }
    void Page(string name) {
        Notice("");
        foreach(var page in new[]{"General","Policy","Chats","Project","Update"}) {
            Get<StackPanel>(page+"Page").Visibility=name==page?Visibility.Visible:Visibility.Collapsed;
            Get<Button>(page+"Tab").SetResourceReference(Control.ForegroundProperty,name==page?"Accent":"Muted");
        }
        ShowVersions();
    }
    void SetupSettings() {
        InitLaunch();
        InitChats();
        InitProject();
        InitRules();
        Click("GeneralTab",()=>Page("General"));
        Click("PolicyTab",()=>Page("Policy"));
        Click("UpdateTab",()=>Page("Update"));
        Click("Appearance",()=>{ SetTheme(theme=="system"?"light":theme=="light"?"dark":"system"); Appearance(); });
        Click("CheckNow",()=>Check(false));
        Click("InstallCore",()=>Install("core"));
        Click("InstallTray",()=>Install("tray"));
        Click("InstallAll",()=>Install("both"));
        foreach(var name in new[]{"WatchOn","MotionOn","WidgetOn","Automatic","Login","Warn","Done","Archive"})
            Click(name,()=>Toggle(name,!On(name)));
    }
    void Appearance() {Get<Button>("Appearance").Content=theme=="light"?"라이트":theme=="dark"?"다크":"Windows";}
    void Toggle(string name,bool value) {
        var button=Get<Button>(name);
        button.Content=value?"켜짐":"꺼짐";
        button.SetResourceReference(Control.ForegroundProperty,value?"Accent":"Muted");
    }
    bool On(string name) {return (string)Get<Button>(name).Content=="켜짐";}
    void LoadOptions(Reply r) {
        DisplayLaunch(r.launchState);
        var o=r.options;
        Toggle("WatchOn",o.anomaly);
        Get<StackPanel>("WatchArea").Visibility=r.supportsWatch?Visibility.Visible:Visibility.Collapsed;
        Toggle("MotionOn",o.motion); Toggle("WidgetOn",o.widget); Toggle("Automatic",o.automatic);
        Toggle("Login",o.startup); Toggle("Warn",o.warning); Toggle("Done",o.completion); Toggle("Archive",o.archive);
        Get<TextBox>("WarnAt").Text=o.percent.ToString();
        Get<TextBox>("Days").Text=o.days.ToString();
        Get<TextBlock>("Support").Text=r.supportsOptions?"알림 및 자동 보관":"본체 0.8.0 이상에서 변경할 수 있습니다.";
        Get<StackPanel>("Policies").IsEnabled=r.supportsOptions;
        LoadRules();
        Appearance();
        ShowVersions();
    }
    bool ValidateOptions() {
        var o=setting.options;
        if(setting.profiles!=null) {
            if(!StoreRule()){Page("Policy");Notice("주의, 경고, 임박은 1~99 사이에서 오름차순으로 입력하세요. 단일 알림은 50~99%입니다.");return false;}
            var globalRule=setting.profiles[0];
            o.warning=globalRule.warning; o.completion=globalRule.completion; o.percent=globalRule.percent;
        } else { o.warning=On("Warn"); o.completion=On("Done"); }
        if((setting.profiles==null && (!int.TryParse(Get<TextBox>("WarnAt").Text,out o.percent) || o.percent<50 || o.percent>99)) ||
           !int.TryParse(Get<TextBox>("Days").Text,out o.days) || o.days<1 || o.days>365) {
            Page("Policy"); Notice("알림 비율은 50~99, 보관 기간은 1~365 사이의 정수로 입력하세요.");return false;
        }
        o.anomaly=On("WatchOn");
        o.motion=On("MotionOn"); o.widget=On("WidgetOn"); o.automatic=On("Automatic");
        o.startup=On("Login"); o.archive=On("Archive");
        return true;
    }
 }
}
