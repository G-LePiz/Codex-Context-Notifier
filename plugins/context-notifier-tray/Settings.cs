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
    public bool autoInstall, quiet, eco, cleanup=true;
    public int quietStart=1320, quietEnd=480;
    public int percent=90, days=30;
    public int widgetMode, widgetTheme, widgetOpacity=100, widgetDisplay;
    public bool suggest, widgetTitle;
    public int bias=1, minModel, maxModel=2, minEffort, maxEffort=2;
 }
 public sealed partial class Reply {
    public string portableJson, transferNote;
    public string learningJson, beforeChoice, afterChoice;
    public NotificationRule[] profiles;
    public string launchState;
    public string sid, ruleRevision, project;
    public Preferences options;
    public bool supportsWatch, supportsAdvice, supportsPersonal, personalEnabled;
    public string optionsRevision, core, latestCore, latestTray, sha, diagnosis, explanation, personalAnalysis;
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
            if(!p.WaitForExit(versions?35000:action=="statistics"?60000:8000)){p.Kill();throw new TimeoutException();}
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
                if(auto)TryUnattended();
            }));
        });
    }
    void ShowVersions() {
        bool core=release!=null && release.coreNew, tray=release!=null && release.trayNew;
        bool ok=release!=null && release.error==null;
        Get<TextBlock>("SettingsLabel").Text=core || tray?"설정 · 새 버전":"설정";
        Get<TextBlock>("Versions").Text="본체    "+(setting==null?"—":setting.core)+(ok?"    /    최신 "+release.latestCore:"")+
            "\n실행 트레이    "+trayVersion+(ok?"    /    최신 "+release.latestTray:"")+
            (setting!=null && setting.core!=trayVersion?"\n조합 확인 필요 · 본체와 트레이 버전을 확인하세요.":"");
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
    static readonly string[] BiasLabels={"절약형","균형형","성능형"};
    static readonly string[] ModelLabels={"Terra","Sol","Astra"};
    static readonly string[] EffortLabels={"Low","Medium","High"};
    static readonly string[] ChoiceNames={"추천 성향","최소 모델","최대 모델","최소 추론 수준","최대 추론 수준"};
    int[] picks={1,0,2,0,2};
    string shownToken;
    void PersonalAction(string op,int value=0) {
        if(modal)return;
        var d=current;
        bool global=op=="enable" || op=="disable" || op=="reset";
        if(!global && (d==null || delayed || d.personalToken==null || d.personalToken!=shownToken)) {
            Notice("최신 추천을 확인한 후 다시 시도하세요.");return;
        }
        modal=true;
        if(op=="reset" && MessageBox.Show(win,"이 PC의 모든 프로젝트에서 평가, 학습 제외 설정, 선호 설정과 개인화 사용 기록을 지우고 개인화를 끌까요? 기존 사용 통계는 유지됩니다.",
            "개인화 초기화",MessageBoxButton.YesNo,MessageBoxImage.Question,MessageBoxResult.No)!=MessageBoxResult.Yes) {
            modal=false;return;
        }
        Request("personal",r=>{
            modal=false;
            if(!r.saved){Notice(r.error??"개인화 설정을 저장하지 못했습니다.");return;}
            if(global && setting!=null) {
                setting.personalEnabled=r.personalEnabled;
                PaintPersonalSwitch();
                Get<TextBlock>("PersonalStatus").Text=r.personalEnabled?"켜짐 · 다음 요청부터 평가할 수 있습니다.":
                    op=="reset"?"초기화 완료 · 개인화 꺼짐":"꺼짐 · 기존 평가와 선호 설정은 유지됩니다.";
            } else Refresh();
        },new {op=op,value=value,sid=d==null?null:d.sid,token=shownToken});
    }
    void PaintPersonalSwitch() {
        Get<Border>("PersonalSettings").Visibility=setting.supportsPersonal?Visibility.Visible:Visibility.Collapsed;
        Get<Button>("PersonalSwitch").Content=setting.personalEnabled?"개인화 끄기":"개인화 켜기";
        Get<TextBlock>("PersonalStatus").Text=setting.personalEnabled?"켜짐 · 추천 카드에서 평가할 수 있습니다.":"꺼짐 · 기본 추천 정책을 사용합니다.";
    }
    void ExportLearning() {
        if(modal || updating)return;
        modal=true;
        Request("learning-export",r=>{
            try {
                if(String.IsNullOrEmpty(r.learningJson)){ Notice(r.error??"내보낼 기록이 없습니다.");return; }
                var dialog=new Microsoft.Win32.SaveFileDialog {
                    FileName="ContextNotifier-learning-"+DateTime.Now.ToString("yyyyMMdd-HHmmss")+".json",
                    Filter="JSON (*.json)|*.json", AddExtension=true, OverwritePrompt=true
                };
                if(dialog.ShowDialog(win)!=true)return;
                File.WriteAllText(dialog.FileName,r.learningJson,new System.Text.UTF8Encoding(false));
                Get<TextBlock>("PersonalStatus").Text="학습 요약을 저장했습니다.";
            } catch(Exception) {
                Notice("학습 요약을 저장하지 못했습니다. 저장 위치와 권한을 확인하세요.");
            } finally { modal=false; }
        });
    }
    void SetupPersonal() {
        Click("LearningExport",()=>ExportLearning());
        Click("LearningToggle",()=>{
            if(current!=null)PersonalAction("exclude",current.personalExcluded?0:1);
        });
        Click("PersonalSwitch",()=>{if(setting!=null)PersonalAction(setting.personalEnabled?"disable":"enable");});
        Click("PersonalReset",()=>PersonalAction("reset"));
        Click("PersonalShow",()=>{
            var panel=Get<StackPanel>("PersonalBody");
            panel.Visibility=panel.Visibility==Visibility.Visible?Visibility.Collapsed:Visibility.Visible;
        });
        PersonalButtons("VoteRow","vote",new[]{"더 가볍게","적절해요","더 높게"});
        PersonalButtons("BiasRow","bias",new[]{"절약 우선","기본 유지","성능 우선"});
        PersonalButtons("ModelRow","model",new[]{"자동","Terra","Sol","Astra"});
    }
    void PersonalButtons(string id,string op,string[] names) {
        for(int i=0;i<names.Length;i++) {
            int value=i-1;
            var b=new Button {Content=names[i],Padding=new Thickness(1,8,1,8),Margin=new Thickness(2,0,2,0)};
            WireHover(b);
            b.Click+=delegate{PersonalAction(op,value);};
            Get<Panel>(id).Children.Add(b);
        }
    }
    void MarkPersonal(string id,int? value) {
        int i=-1;
        foreach(Button b in Get<Panel>(id).Children) {
            bool selected=value==i++;
            b.SetResourceReference(Control.BackgroundProperty,selected?"Accent":"Back");
            b.SetResourceReference(Control.ForegroundProperty,selected?"SelectedInk":"Ink");
            System.Windows.Automation.AutomationProperties.SetName(b,b.Content+(selected?" 선택됨":""));
        }
    }
    void PaintPersonal(Sample d) {
        bool ready=!String.IsNullOrEmpty(d.personalToken);
        Get<StackPanel>("PersonalCard").Visibility=ready?Visibility.Visible:Visibility.Collapsed;
        if(shownToken!=d.personalToken)Get<StackPanel>("PersonalBody").Visibility=Visibility.Collapsed;
        shownToken=d.personalToken;
        if(!ready)return;
        Get<Button>("PersonalShow").Content=d.personalTask+(d.personalExcluded?" · 학습 제외 중 · 관리":" · 추천 평가 및 선호 설정");
        Get<Button>("LearningToggle").Content=d.personalTask+(d.personalExcluded?" 학습 재개":" 학습 제외");
        Get<StackPanel>("LearningControls").Visibility=d.personalExcluded?Visibility.Collapsed:Visibility.Visible;
        Get<TextBlock>("PersonalNote").Text=String.IsNullOrEmpty(d.personalCalibration)?d.personalNote:d.personalCalibration;
        Get<TextBlock>("PersonalNote").Visibility=String.IsNullOrEmpty(d.personalNote)?Visibility.Collapsed:Visibility.Visible;
        Get<TextBlock>("PersonalProject").Text="프로젝트 · "+d.projectName;
        Get<TextBlock>("PersonalTask").Text=d.personalTask+" 작업의 선호 모델";
        Get<TextBlock>("PersonalSummary").Text=d.personalVotes+"\n"+d.personalUsage;
        MarkPersonal("VoteRow",d.personalVote);
        MarkPersonal("BiasRow",d.personalBias);
        MarkPersonal("ModelRow",d.personalModel);
    }
    string explanationKey;
    string ExplanationKey(Sample d) {
        if(d==null || String.IsNullOrEmpty(d.advice))return null;
        return String.Join("|",d.sid,d.adviceStamp.ToString(),d.advice,d.advicePolicy,d.adviceStyle,
            d.personalExcluded.ToString(),d.adviceOrigin,d.personalToken,d.personalVotes,d.personalUsage,d.personalNote,d.personalBias.ToString(),d.personalModel.ToString());
    }
    void HideExplanation() {
        explanationKey=null;
        Get<StackPanel>("ExplainBody").Visibility=Visibility.Collapsed;
        Get<TextBlock>("ExplainText").Text=Get<TextBlock>("ProfileText").Text="";
        Get<Button>("WhyAdvice").Content="추천 근거 상세 · 개인화 분석";
    }
    void ShowExplanation(Reply r) {
        Get<TextBlock>("ExplainText").Text=r.explanation;
        Get<TextBlock>("ProfileText").Text=r.personalAnalysis;
        Get<Panel>("LearningDelta").Visibility=String.IsNullOrEmpty(r.beforeChoice)?Visibility.Collapsed:Visibility.Visible;
        Get<TextBlock>("BeforeChoice").Text=r.beforeChoice;
        Get<TextBlock>("AfterChoice").Text=r.afterChoice;
        Get<StackPanel>("ExplainBody").Visibility=Visibility.Visible;
        Get<Button>("WhyAdvice").Content="추천 근거 접기";
    }
    void ExplainAdvice() {
        if(explanationKey!=null){HideExplanation();return;}
        var d=current;
        var key=ExplanationKey(d);
        if(delayed || key==null || updating){Notice("조회가 끝난 뒤 다시 확인하세요.");return;}
        explanationKey=key;
        Get<Button>("WhyAdvice").Content="분석 중…";
        Request("explain",r=>{
            if(explanationKey!=key)return;
            if(delayed || ExplanationKey(current)!=key || String.IsNullOrEmpty(r.explanation)) {
                HideExplanation();
                Notice(r.error??"요청이 변경됐습니다. 다시 확인하세요.");
                return;
            }
            ShowExplanation(r);
        },new {sid=d.sid,stamp=d.adviceStamp,choice=d.advice,token=d.personalToken});
    }
    void SetupAdvice() {
        Click("WhyAdvice",ExplainAdvice);
        SetupPersonal();
        Click("AdviceSettings",()=>Page("Advice"));
        Click("AdviceBack",()=>Page("General"));
        Click("AdviceReset",()=>{ picks=new[]{1,0,2,0,2}; alertLevel=2;alertInterval=10;PaintAlerts();PaintChoices(); });
        Click("SuggestOn",()=>{Toggle("SuggestOn",!On("SuggestOn"));PaintChoices();});
        for(int row=0;row<5;row++) {
            var labels=row==0?BiasLabels:row<3?ModelLabels:EffortLabels;
            for(int col=0;col<3;col++) {
                int r=row,c=col;
                var b=new Button {Content=labels[c],Margin=new Thickness(2,0,2,0),Padding=new Thickness(2,9,2,9)};
                WireHover(b);
                b.Click+=delegate {
                    picks[r]=c;
                    if(r==1 || r==3)picks[r+1]=Math.Max(picks[r+1],c);
                    if(r==2 || r==4)picks[r-1]=Math.Min(picks[r-1],c);
                    PaintChoices();
                };
                Get<Panel>("Choice"+r).Children.Add(b);
            }
        }
    }
    void PaintChoices() {
        for(int row=0;row<5;row++) {
            var buttons=Get<Panel>("Choice"+row).Children;
            for(int col=0;col<buttons.Count;col++) {
                var b=(Button)buttons[col];
                bool active=picks[row]==col;
                b.SetResourceReference(Control.BackgroundProperty,active?"Accent":"Back");
                b.SetResourceReference(Control.ForegroundProperty,active?"SelectedInk":"Ink");
                b.FontWeight=active?FontWeights.Bold:FontWeights.Medium;
                System.Windows.Automation.AutomationProperties.SetName(b,ChoiceNames[row]+" "+b.Content+(active?" 선택됨":""));
            }
        }
        Get<TextBlock>("StyleSummary").Text=BiasLabels[picks[0]];
        Get<TextBlock>("BiasInfo").Text=new[]{
            "구독별 추천표에서 한 단계 가벼운 설정을 우선합니다.",
            "구독과 요청 난이도에 맞는 기본 추천을 사용합니다.",
            "구독별 추천표에서 한 단계 높은 설정을 우선합니다."}[picks[0]];
        Get<TextBlock>("BoundsInfo").Text=(On("SuggestOn")?"저장 후 다음 요청부터 적용됩니다.":"일반에서 모델·추론 수준 추천을 켜면 적용됩니다.")+
            " 최소와 최대를 같게 설정하면 해당 값으로 추천합니다. 실제 모델은 자동으로 변경되지 않습니다.";
    }
    void SearchSettings() {
        var box=Get<TextBox>("FindSetting");
        var results=Get<StackPanel>("FindResults");
        string query=box.Text.Replace(" ","").Trim();
        results.Children.Clear();
        results.Visibility=Get<Button>("ClearSearch").Visibility=query==""?Visibility.Collapsed:Visibility.Visible;
        Get<TextBlock>("FindHint").Visibility=query==""?Visibility.Visible:Visibility.Collapsed;
        if(query=="")return;
        string[][] links={
            new[]{"빠른 설정","GeneralTab","SetupAssistant"},
            new[]{"저부하 모드 · CPU · 갱신 주기","GeneralTab","Eco"},
            new[]{"방해 금지 시간 · 알림 예약","AdviceSettings","QuietHours"},
            new[]{"기본 설정 백업 · 가져오기","UpdateTab","ExportDefaults"},
            new[]{"학습 자료 이전 · 복원","UpdateTab","ImportProfile"},
            new[]{"기록 자동 정리","UpdateTab","Cleanup"},
            new[]{"정식 버전 자동 확인 · 자동 설치","UpdateTab","Automatic"},
            new[]{"테마 · 화면 모드","GeneralTab","Appearance"},
            new[]{"작업표시줄 위젯","GeneralTab","WidgetOn"},
            new[]{"위젯 크기 · 표시 항목 · 테마 · 불투명도 · 모니터","GeneralTab","WidgetLayout"},
            new[]{"애니메이션","GeneralTab","MotionOn"},
            new[]{"모델·추론 수준 추천 켜기","GeneralTab","SuggestOn"},
            new[]{"추천 성향 · 최소·최대 모델과 추론 범위","AdviceSettings","Choice0"},
            new[]{"개인화 추천 · 평가 초기화","AdviceSettings","PersonalSettings"},
            new[]{"추천 알림 · 신뢰도 · 간격 · 이력","AdviceSettings","AlertLevel"},
            new[]{"사용량 이상 징후 알림","GeneralTab","WatchOn"},
            new[]{"자동 실행 · 시작 메뉴 · 바로가기 복구","GeneralTab","LaunchState"},
            new[]{"자동 압축 기준 · 토큰","GeneralTab","Limits"},
            new[]{"압축 알림 · 경고 비율","PolicyTab","Policies"},
            new[]{"자동 보관 · 미사용 기간","PolicyTab","Days"},
            new[]{"채팅 · 인수인계 · 제외","ChatsTab","ChatsPage"},
            new[]{"프로젝트 관리","ProjectTab","ProjectPage"},
            new[]{"버전 · 업데이트 · 진단","UpdateTab","UpdatePage"}
        };
        foreach(var entry in links) {
            if(entry[0].Replace(" ","").IndexOf(query,StringComparison.OrdinalIgnoreCase)<0)continue;
            var link=entry;
            var button=new Button {Content=link[0]+"  ›",HorizontalContentAlignment=HorizontalAlignment.Left,
                Padding=new Thickness(10,7,10,7)};
            button.SetResourceReference(Control.ForegroundProperty,"Accent");
            button.Click+=delegate {
                var tab=Get<Button>(link[1]);
                if(setting==null || !tab.IsEnabled)return;
                box.Clear();
                tab.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                win.Dispatcher.BeginInvoke(DispatcherPriority.Loaded,new Action(()=>{
                    if(!Editing)return;
                    var target=Get<FrameworkElement>(link[2]);
                    if(target.IsVisible)target.BringIntoView();
                    else Notice("현재 사용할 수 없는 설정입니다.");
                }));
            };
            WireHover(button);
            results.Children.Add(button);
        }
        if(results.Children.Count==0)results.Children.Add(InsightLine("일치하는 설정이 없습니다."));
    }
    void Page(string name) {
        Get<TextBox>("FindSetting").Clear();
        Get<ScrollViewer>("PageScroll").ScrollToTop();
        Notice("");
        Get<StackPanel>("AdvicePage").Visibility=name=="Advice"?Visibility.Visible:Visibility.Collapsed;
        foreach(var page in new[]{"General","Policy","Chats","Project","Update"}) {
            Get<StackPanel>(page+"Page").Visibility=name==page?Visibility.Visible:Visibility.Collapsed;
            bool active=name==page || (page=="General" && name=="Advice");
            Get<Button>(page+"Tab").SetResourceReference(Control.ForegroundProperty,active?"SelectedInk":"Muted");
            Get<Button>(page+"Tab").SetResourceReference(Control.BackgroundProperty,active?"Accent":"Card");
        }
        ShowVersions();
    }
    void Diagnose() {
        var text=Get<TextBlock>("Diagnosis");
        var copy=Get<Button>("CopyDiagnosis");
        text.Text="로컬 기록을 확인하고 있습니다…";
        copy.IsEnabled=false;
        Request("diagnose",r=>{
            if(String.IsNullOrEmpty(r.diagnosis)) {
                text.Text="진단을 완료하지 못했습니다. 잠시 후 다시 검사하세요.";
                return;
            }
            string latest=release==null || release.error!=null?"미확인":
                release.coreNew || release.trayNew?"업데이트 있음":"새 버전 없음";
            string source=lastSuccess==default(DateTime)?"미확인":delayed?"조회 지연":
                current==null?"대화 없음":SelectionLabel(current);
            text.Text="검사 시각  "+DateTime.Now.ToString("MM-dd HH:mm:ss")+
                "\n본체 "+(setting==null?"미확인":setting.core)+" · 트레이 "+trayVersion+
                "\n정식 버전 확인  "+latest+
                "\n최근 대화 선택  "+source+screenHealth+
                (delayed || current==null || String.IsNullOrEmpty(current.selectionReason) ? "" :
                    "\n선택 근거  "+current.selectionReason+(current.outsideRecent?" · 최근 목록 밖":""))+
                "\n조회 실패 연속 "+failures+"회 · 재시작 "+readerRestarts+"회"+
                "\n추천 표시  "+(delayed?"조회 지연":current==null?"대화 없음":current.adviceStatus??"미확인")+
                (delayed || current==null || String.IsNullOrEmpty(current.advice) ? "" :
                    "\n추천 경로  "+(current.adviceOrigin??(current.adviceRecovered?"대화 기록에서 복구":"입력 훅")))+
                (delayed || current==null || String.IsNullOrEmpty(current.syncHealth) ? "" : "\n"+current.syncHealth)+
                "\nWindows 알림  "+NotificationState()+"\n"+r.diagnosis+screenHistory.Summary();
            copy.IsEnabled=true;
        });
    }
    static bool QuietAt(Preferences o, int minute) {
        if(o==null || !o.quiet || o.quietStart==o.quietEnd)return false;
        return o.quietStart<o.quietEnd ? minute>=o.quietStart && minute<o.quietEnd :
            minute>=o.quietStart || minute<o.quietEnd;
    }
    static string ClockLabel(int n) { return (n/60).ToString("00")+":"+(n%60).ToString("00"); }
    static bool ClockMinutes(string text,out int value) {
        DateTime dt;
        bool ok=DateTime.TryParseExact(text.Trim(),"HH:mm",System.Globalization.CultureInfo.InvariantCulture,
            System.Globalization.DateTimeStyles.None,out dt);
        value=dt.Hour*60+dt.Minute;
        return ok;
    }
    static bool Eligible(Preferences o,Reply r) {
        return o!=null && o.automatic && o.autoInstall && r!=null && r.error==null &&
            r.coreNew && r.trayNew && !String.IsNullOrEmpty(r.latestCore) && r.latestCore==r.latestTray &&
            System.Text.RegularExpressions.Regex.IsMatch(r.sha??"",@"\A[a-f0-9]{40}\z");
    }
    void TryUnattended() {
        if(!Eligible(options,release) || win.IsVisible || Editing || modal || updating || closing || disposed)return;
        // Record before shutting down. The previous build may restart after rollback.
        try {
            string marker=Path.Combine(Path.GetDirectoryName(themeFile),"auto-attempt.txt");
            if(File.Exists(marker) && File.ReadAllText(marker)==release.sha)return;
            File.WriteAllText(marker,release.sha);
        } catch(Exception){return;}
        Install("both");
    }
    void SetupAssistant() {
        if(setting==null || updating || modal)return;
        modal=true;
        try {
            var a=MessageBox.Show(win,"1 / 2    화면 갱신\n\n저부하 모드를 사용할까요?\n트레이 갱신 간격을 늘리고 애니메이션을 줄입니다.",
                "빠른 설정",MessageBoxButton.YesNoCancel,MessageBoxImage.Question);
            if(a==MessageBoxResult.Cancel)return;
            var b=MessageBox.Show(win,"2 / 2    모델 추천\n\n대화별 추천을 표시할까요?\n개인화 학습 설정은 유지됩니다. 설정 화면에서 저장해야 적용됩니다.",
                "빠른 설정",MessageBoxButton.YesNoCancel,MessageBoxImage.Question);
            if(b==MessageBoxResult.Cancel)return;
            Toggle("Eco",a==MessageBoxResult.Yes);
            if(a==MessageBoxResult.Yes)Toggle("MotionOn",false);
            if(setting.supportsAdvice)Toggle("SuggestOn",b==MessageBoxResult.Yes);
            Notice("빠른 설정을 확인한 후 저장하세요.");
        } finally {modal=false;}
    }
    void Transfer(string kind,bool restore) {
        if(setting==null || updating || modal)return;
        bool project=kind=="project";
        if(project && (String.IsNullOrEmpty(setting.project)||String.IsNullOrEmpty(setting.sid))) {
            Notice("현재 프로젝트를 확인한 후 설정을 다시 열어 주세요.");return;
        }
        modal=true;
        string body=null;
        try {
            if(restore) {
                var dialog=new Microsoft.Win32.OpenFileDialog {Filter="JSON (*.json)|*.json"};
                if(dialog.ShowDialog(win)!=true){modal=false;return;}
                if(new FileInfo(dialog.FileName).Length>262144)throw new InvalidDataException();
                body=File.ReadAllText(dialog.FileName);
                if(String.IsNullOrWhiteSpace(body))throw new InvalidDataException();
                string ask=project?"현재 프로젝트("+setting.project+")의 학습 자료를 교체할까요?\n이전 자료는 자동 백업됩니다. 즉시 적용되며 개인화 켜짐 여부는 유지됩니다.":
                    "저장하지 않은 편집을 취소하고 파일의 기본 설정을 미리 볼까요?\n확인 후 저장해야 적용됩니다.";
                if(MessageBox.Show(win,ask,"가져오기",MessageBoxButton.YesNo,MessageBoxImage.Question,
                        MessageBoxResult.No)!=MessageBoxResult.Yes){modal=false;return;}
            }
        } catch(Exception){modal=false;Notice("가져올 JSON 파일을 확인하세요 (최대 256 KB).");return;}
        Request("portable",r=>{
            try {
                if(r.error!=null){Notice(r.error);return;}
                if(!restore) {
                    var save=new Microsoft.Win32.SaveFileDialog {FileName="ContextNotifier-"+kind+"-"+DateTime.Now.ToString("yyyyMMdd-HHmmss")+".json",
                        Filter="JSON (*.json)|*.json",AddExtension=true,OverwritePrompt=true};
                    if(!String.IsNullOrEmpty(r.portableJson) && save.ShowDialog(win)==true) {
                        File.WriteAllText(save.FileName,r.portableJson,new System.Text.UTF8Encoding(false));
                        Notice("저장된 자료를 내보냈습니다.");
                    }
                } else if(project)Notice(r.transferNote??"가져오지 못했습니다.");
                else if(r.options!=null) {
                    setting.options=r.options;
                    if(setting.profiles!=null && setting.profiles.Length>0) {
                        var g=setting.profiles[0];
                        g.warning=r.options.warning;g.completion=r.options.completion;g.percent=r.options.percent;
                    }
                    LoadOptions(setting);
                    Notice("불러온 설정을 확인한 뒤 저장하세요.");
                }
            } catch(Exception){Notice("파일 또는 설정을 확인하세요.");}
            finally {modal=false;}
        },new {kind=kind,body=body,sid=setting.sid,project=setting.project});
    }
    void SetupSettings() {
        Click("SetupAssistant",SetupAssistant);
        Click("ExportDefaults",()=>Transfer("settings",false));
        Click("ImportDefaults",()=>Transfer("settings",true));
        Click("ExportProfile",()=>Transfer("project",false));
        Click("ImportProfile",()=>Transfer("project",true));
        var find=Get<TextBox>("FindSetting");
        find.TextChanged+=delegate {SearchSettings();};
        find.KeyDown+=(s,e)=>{
            var results=Get<StackPanel>("FindResults").Children;
            if(e.Key==System.Windows.Input.Key.Enter && results.Count>0 && results[0] is Button) {
                ((Button)results[0]).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                e.Handled=true;
            }
        };
        Click("ClearSearch",()=>{find.Clear();find.Focus();});
        InitLaunch();
        InitChats();
        InitProject();
        InitRules();
        Click("GeneralTab",()=>Page("General"));
        Click("PolicyTab",()=>Page("Policy"));
        Click("UpdateTab",()=>Page("Update"));
        Click("Appearance",()=>{ SetTheme(theme=="system"?"light":theme=="light"?"dark":"system"); Appearance(); });
        Click("CheckNow",()=>Check(false));
        Click("Diagnose",Diagnose);
        Click("CopyDiagnosis",()=>{
            try { Clipboard.SetText(Get<TextBlock>("Diagnosis").Text); Notice("진단 결과를 복사했습니다."); }
            catch(System.Runtime.InteropServices.ExternalException) { Notice("클립보드가 사용 중입니다."); }
        });
        Click("InstallCore",()=>Install("core"));
        Click("InstallTray",()=>Install("tray"));
        Click("InstallAll",()=>Install("both"));
        SetupAdvice();
        SetupWidgetOptions();
        foreach(var name in new[]{"WatchOn","MotionOn","WidgetOn","Automatic","AutoInstall","Eco","Cleanup","QuietHours","Login","Warn","Done","Archive"})
            Click(name,()=>Toggle(name,!On(name)));
    }
    void Appearance() {Get<Button>("Appearance").Content=theme=="light"?"라이트":theme=="dark"?"다크":"Windows";}
    void Toggle(string name,bool value) {
        var button=Get<Button>(name);
        button.Content=value?"켜짐":"꺼짐";
        if(name=="Eco")
            Get<TextBlock>("EcoHint").Text=value?
                "저장 후 현재 화면을 창에서 3초, 배경에서 5초마다 확인합니다. 그래프는 30초마다 갱신합니다.":
                "기본 갱신 간격은 창에서 1초, 배경에서 2초입니다. 저부하 모드를 켜면 각각 3초와 5초로 늘어납니다.";
        if(name=="Automatic") {
            Get<Button>("AutoInstall").IsEnabled=value;
            if(!value)Toggle("AutoInstall",false);
            Get<TextBlock>("InstallHint").Text=value?
                "창이 숨겨져 있고 본체와 트레이에 같은 새 버전이 있을 때 함께 설치합니다. 실패한 버전은 직접 재시도하세요.":
                "자동 설치를 사용하려면 하루 한 번 자동 확인을 먼저 켜세요.";
        }
        button.SetResourceReference(Control.ForegroundProperty,value?"Accent":"Muted");
    }
    bool On(string name) {return (string)Get<Button>(name).Content=="켜짐";}
    void LoadOptions(Reply r) {
        DisplayLaunch(r.launchState);
        var o=r.options;
        Toggle("AutoInstall",o.autoInstall);Toggle("Eco",o.eco);Toggle("QuietHours",o.quiet);Toggle("Cleanup",o.cleanup);
        Get<TextBox>("QuietStart").Text=ClockLabel(o.quietStart);
        Get<TextBox>("QuietEnd").Text=ClockLabel(o.quietEnd);
        Toggle("WatchOn",o.anomaly);
        Toggle("SuggestOn",o.suggest);
        PaintPersonalSwitch();
        PaintHistory();
        alertLevel=alerts.level;alertInterval=alerts.interval;PaintAlerts();
        picks=new[]{o.bias,o.minModel,o.maxModel,o.minEffort,o.maxEffort};
        PaintChoices();
        Get<StackPanel>("AdviceArea").Visibility=r.supportsAdvice?Visibility.Visible:Visibility.Collapsed;
        Get<StackPanel>("WatchArea").Visibility=r.supportsWatch?Visibility.Visible:Visibility.Collapsed;
        LoadWidgetOptions(o);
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
        o.eco=On("Eco");o.quiet=On("QuietHours");o.cleanup=On("Cleanup");
        if(!ClockMinutes(Get<TextBox>("QuietStart").Text,out o.quietStart) ||
           !ClockMinutes(Get<TextBox>("QuietEnd").Text,out o.quietEnd) || (o.quiet && o.quietStart==o.quietEnd)) {
            Page("General");Notice("방해 금지 시작과 종료를 서로 다른 HH:mm 시각으로 입력하세요."); return false;
        }
        o.autoInstall=On("Automatic") && On("AutoInstall");
        o.anomaly=On("WatchOn");
        o.suggest=On("SuggestOn");
        o.bias=picks[0]; o.minModel=picks[1]; o.maxModel=picks[2];
        o.minEffort=picks[3]; o.maxEffort=picks[4];
        StoreWidgetOptions(o);
        o.motion=On("MotionOn"); o.widget=On("WidgetOn"); o.automatic=On("Automatic");
        o.startup=On("Login"); o.archive=On("Archive");
        return true;
    }
 }
}
