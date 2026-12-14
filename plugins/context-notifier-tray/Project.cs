using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace ContextNotifier {
 public sealed class ProjectRow {
    public string id,title,suffix,measured;
    public Usage usage;
    public long? limit,warning,caution,early,urgent;
    public bool multi;
    public bool selected,hasNote,excluded;
    public long? used,window,remaining;
 }
 public sealed partial class Reply {
    public int pages,matched,chatCount;
    public int? noteCount,excludedCount;
    public ProjectRow[] projectRows;
    public string checkedAt;
 }
 public partial class Tray {
    Reply projectData;
    string projectGroup="all",projectQuery="";
    string projectOrder="recent",projectDetail;
    bool projectAuto=true,projectBusy;
    DateTime projectDue;
    int projectPage;
    void ProjectTick() {
        if(!projectAuto || projectBusy || updating || modal || closing || !Editing || !Get<StackPanel>("ProjectPage").IsVisible ||
           DateTime.UtcNow<projectDue || Get<TextBox>("ProjectQuery").Text.Trim()!=projectQuery)return;
        LoadProject(projectGroup,projectPage,true);
    }
    void BackToProject() {
        if(updating)return;
        projectDetail=null;
        LoadProject(projectGroup,projectPage);
    }
    void InitProject() {
        Click("ProjectBack",BackToProject);
        Click("ProjectAuto",()=>{
            projectAuto=!projectAuto;
            Get<Button>("ProjectAuto").Content=projectAuto?"자동 갱신 켜짐":"자동 갱신 꺼짐";
            projectDue=DateTime.UtcNow;
        });
        foreach(var name in new[]{"OrderRecent","OrderUsage","OrderRemaining"})
            Click(name,()=>{
                if(updating)return;
                projectOrder=name=="OrderRecent"?"recent":name=="OrderUsage"?"usage":"remaining";
                SearchProject(projectGroup);
            });
        Click("ProjectTab",()=>{
            if(updating || setting==null)return;
            Page("Project");
            projectDetail=null;
            projectOrder="recent";
            Get<TextBox>("ProjectQuery").Text=projectQuery="";
            LoadProject("all",0);
        });
        Click("ProjectRefresh",()=>{
            if(projectDetail==null && Get<TextBox>("ProjectQuery").Text.Trim()!=projectQuery)SearchProject(projectGroup);
            else LoadProject(projectGroup,projectData==null?0:projectData.page);
        });
        Click("ProjectPrev",()=>LoadProject(projectGroup,projectData.page-1));
        Click("ProjectNext",()=>LoadProject(projectGroup,projectData.page+1));
        Click("ProjectAll",()=>SearchProject("all"));
        Click("ProjectNotes",()=>SearchProject("notes"));
        Click("ProjectExcluded",()=>SearchProject("excluded"));
        Click("ProjectFind",()=>SearchProject(projectGroup));
        Get<TextBox>("ProjectQuery").TextChanged+=delegate {
            Get<TextBlock>("ProjectHint").Visibility=Get<TextBox>("ProjectQuery").Text.Length==0?Visibility.Visible:Visibility.Collapsed;
        };
        Get<TextBox>("ProjectQuery").KeyDown+=(sender,e)=>{
            if(e.Key==System.Windows.Input.Key.Enter) {e.Handled=true;SearchProject(projectGroup);}
        };
    }
    void SearchProject(string group) {
        if(updating)return;
        projectQuery=Get<TextBox>("ProjectQuery").Text.Trim();
        LoadProject(group,0);
    }
    void LoadProject(string group,int page,bool automatic=false) {
        if(updating || setting==null)return;
        projectGroup=group;
        projectPage=page;
        var panel=Get<StackPanel>("ProjectPage");
        var status=Get<TextBlock>("ProjectStatus");
        var input=new {sid=current==null?null:current.sid,group,page,query=projectQuery,order=projectOrder,detail=projectDetail};
        Action<Reply> complete=r=>{
            projectDue=DateTime.UtcNow.AddSeconds(10);
            panel.IsEnabled=true;
            if(!Editing || !panel.IsVisible)return;
            Get<StackPanel>("ProjectList").Children.Clear();
            Get<Grid>("ProjectPager").Visibility=Visibility.Collapsed;
            projectData=r.error==null?r:null;
            if(r.error!=null){
                status.Text=r.error;
                foreach(var key in new[]{"ChatTotal","NoteTotal","ExcludedTotal"})Get<TextBlock>(key).Text="—";
                return;
            }
            projectPage=r.page;
            RenderProject(r);
        };
        if(automatic) {
            // A click or tab change during a background read wins over stale data.
            int version=generation;
            projectBusy=true;
            System.Threading.Tasks.Task.Run(()=>Bridge("project",input)).ContinueWith(task=>{
                var result=task.Exception!=null?new Reply {error="조회 지연 · 다시 확인합니다."}:task.Result;
                if(!disposed)win.Dispatcher.BeginInvoke(new Action(()=>{
                    projectBusy=false;
                    if(!disposed && projectAuto && version==generation && !closing && panel.IsVisible &&
                       Get<TextBox>("ProjectQuery").Text.Trim()==projectQuery)complete(result);
                }));
            });
            return;
        }
        panel.IsEnabled=false;
        Notice("");
        status.Text="프로젝트 확인 중…";
        var target=Get<TextBlock>("ProjectTarget");
        target.Text=(selected==null?"최근 활동 기준  ·  ":"고정 기준  ·  ")+(current==null?"선택 없음":current.title);
        Get<TextBlock>("ProjectFootnote").Text=projectDetail==null?
            "채팅 선택 시 상세 보기  ·  압축까지 남은 토큰은 추정값":
            "캐시 입력과 추론 출력은 합계에 다시 더하지 않습니다.";
        target.ToolTip=target.Text;
        Get<Button>("ProjectBack").Visibility=projectDetail==null?Visibility.Collapsed:Visibility.Visible;
        Get<StackPanel>("ProjectControls").Visibility=Get<System.Windows.Controls.Primitives.UniformGrid>("ProjectFilters").Visibility=
            projectDetail==null?Visibility.Visible:Visibility.Collapsed;
        Get<TextBlock>("ProjectHeading").Text="프로젝트";
        Get<TextBlock>("ProjectHeading").ToolTip=null;
        Get<StackPanel>("ProjectList").Children.Clear();
        Get<Grid>("ProjectPager").Visibility=Visibility.Collapsed;
        foreach(var key in new[]{"ChatTotal","NoteTotal","ExcludedTotal"})Get<TextBlock>(key).Text="—";
        Request("project",complete,input);
    }
    void RenderProject(Reply r) {
        foreach(var name in new[]{"OrderRecent","OrderUsage","OrderRemaining"}) {
            bool active=name==(projectOrder=="recent"?"OrderRecent":projectOrder=="usage"?"OrderUsage":"OrderRemaining");
            var button=Get<Button>(name);
            button.SetResourceReference(Control.ForegroundProperty,active?"Accent":"Muted");
            if(active)button.SetResourceReference(Control.BackgroundProperty,"Card");
            else button.Background=Brushes.Transparent;
        }
        var label=Get<TextBlock>("ProjectHeading");
        label.Text=r.project;
        label.ToolTip=r.project;
        Get<TextBlock>("ChatTotal").Text=Num(r.chatCount);
        Get<TextBlock>("NoteTotal").Text=Num(r.noteCount);
        Get<TextBlock>("ExcludedTotal").Text=Num(r.excludedCount);
        foreach(var name in new[]{"ProjectAll","ProjectNotes","ProjectExcluded"}) {
            bool active=name==(projectGroup=="all"?"ProjectAll":projectGroup=="notes"?"ProjectNotes":"ProjectExcluded");
            var button=Get<Button>(name);
            button.SetResourceReference(Control.ForegroundProperty,active?"Accent":"Ink");
            if(active)button.SetResourceReference(Control.BackgroundProperty,"Card");
            else button.Background=Brushes.Transparent;
        }
        Get<TextBlock>("ProjectStatus").Text=(projectDetail!=null?"상세 보기":r.matched==0?"결과 없음":r.matched+"개")+"     "+r.checkedAt+" 조회";
        foreach(var row in r.projectRows)AddProjectRow(row);
        Get<Grid>("ProjectPager").Visibility=projectDetail==null && r.pages>1?Visibility.Visible:Visibility.Collapsed;
        Get<Button>("ProjectPrev").IsEnabled=r.page>0;
        Get<Button>("ProjectNext").IsEnabled=r.page+1<r.pages;
        Get<TextBlock>("ProjectNumber").Text=(r.page+1)+" / "+r.pages;
    }
    void AddProjectRow(ProjectRow row) {
        var stack=new StackPanel { Margin=new Thickness(0,10,0,7) };
        var line=new DockPanel();
        double fraction=row.window.HasValue && row.used.HasValue?(double)row.used.Value/row.window.Value:-1;
        int level=Level(new Sample {used=row.used,window=row.window,limit=row.limit,warning=row.warning,
            multi=row.multi,urgent=row.urgent,early=row.early,caution=row.caution});
        string health=level<0?"측정 대기":level==2?"압축 임박":level==3?"경고":level==1?"주의":"여유";
        var percent=new TextBlock {Text=fraction<0?"—":fraction.ToString("P1",System.Globalization.CultureInfo.GetCultureInfo("ko-KR")),
                                  FontWeight=FontWeights.SemiBold,Margin=new Thickness(8,0,0,0)};
        percent.Text=health+"  "+percent.Text;
        percent.SetResourceReference(TextBlock.ForegroundProperty,"ProjectLevel"+level);
        DockPanel.SetDock(percent,Dock.Right);
        line.Children.Add(percent);
        line.Children.Add(new TextBlock {Text=(row.selected?"●  ":"")+row.title,ToolTip=row.title+" · "+row.suffix,
            TextWrapping=projectDetail==null?TextWrapping.NoWrap:TextWrapping.Wrap,
            TextTrimming=TextTrimming.CharacterEllipsis,FontWeight=FontWeights.SemiBold});
        stack.Children.Add(line);
        var track=new Border {Height=5,CornerRadius=new CornerRadius(3),Margin=new Thickness(0,7,0,5)};
        track.SetResourceReference(Border.BackgroundProperty,"Track");
        if(fraction>0) {
            var fill=new Border {CornerRadius=new CornerRadius(3),HorizontalAlignment=HorizontalAlignment.Left,
                                 Background=level==2?Gradient("#F0826D","#EC365D"):level>0?Gradient("#F39B32","#D46A10"):Gradient("#3889EB","#13B89B")};
            track.SizeChanged+=delegate {fill.Width=track.ActualWidth*Math.Min(1,fraction);};
            track.Child=fill;
        }
        stack.Children.Add(track);
        string usage=row.used.HasValue?Num(row.used)+" / "+Num(row.window):"측정 기록 없음";
        stack.Children.Add(new TextBlock {Text=usage+"   ·   압축까지 "+Num(row.remaining),Style=(Style)win.Resources["Quiet"],TextWrapping=TextWrapping.Wrap});
        string stamp=row.measured!=null && row.measured.Length>=16?row.measured.Substring(5,11):"";
        var tags=new TextBlock {Text=row.suffix+(stamp==""?"":"   ·   "+stamp)+(row.hasNote?"   ·   인수인계":"")+
            (row.excluded?"   ·   보관 제외":""),Margin=new Thickness(0,3,0,0),Style=(Style)win.Resources["Quiet"],TextWrapping=TextWrapping.Wrap};
        stack.Children.Add(tags);
        var list=Get<StackPanel>("ProjectList");
        if(projectDetail!=null) {
            list.Children.Add(stack);
            var u=row.usage??new Usage();
            var divider=new Border {Height=1,Margin=new Thickness(0,12,0,6)};
            divider.SetResourceReference(Border.BackgroundProperty,"Line");
            stack.Children.Add(divider);
            AddProjectMetric(stack,"측정 시각",row.measured??"기록 없음");
            AddProjectMetric(stack,"입력",Num(u.input_tokens));
            AddProjectMetric(stack,"캐시 입력",Num(u.cached_input_tokens));
            AddProjectMetric(stack,"출력",Num(u.output_tokens));
            AddProjectMetric(stack,"추론 출력",Num(u.reasoning_output_tokens));
            AddProjectMetric(stack,"컨텍스트 여유",Delta(row.window,row.used));
            AddProjectMetric(stack,"사전 알림 · 추정",Num(row.warning));
            AddProjectMetric(stack,"자동 압축 · 추정",Num(row.limit));
            return;
        }
        var open=new Button {Content=stack,Padding=new Thickness(6,0,6,0),HorizontalContentAlignment=HorizontalAlignment.Stretch};
        System.Windows.Automation.AutomationProperties.SetName(open,row.title+" · 상세 보기");
        WireHover(open);
        open.Click+=delegate {
            if(updating)return;
            projectDetail=row.id;
            LoadProject(projectGroup,projectPage);
        };
        list.Children.Add(open);
    }
    void AddProjectMetric(StackPanel stack,string key,string value) {
        var dock=new DockPanel {Margin=new Thickness(0,5,0,2)};
        var right=new TextBlock {Text=value,FontSize=13};
        DockPanel.SetDock(right,Dock.Right);
        dock.Children.Add(right);
        dock.Children.Add(new TextBlock {Text=key,Style=(Style)win.Resources["Quiet"]});
        stack.Children.Add(dock);
    }
 }
}
