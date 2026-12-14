using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace ContextNotifier {
 public sealed class ProjectRow {
    public string title,suffix,measured;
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
    void InitProject() {
        Click("ProjectTab",()=>{
            if(updating || setting==null)return;
            Page("Project");
            Get<TextBox>("ProjectQuery").Text=projectQuery="";
            LoadProject("all",0);
        });
        Click("ProjectRefresh",()=>{
            if(Get<TextBox>("ProjectQuery").Text.Trim()!=projectQuery)SearchProject(projectGroup);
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
        projectQuery=Get<TextBox>("ProjectQuery").Text.Trim();
        LoadProject(group,0);
    }
    void LoadProject(string group,int page) {
        if(updating || setting==null)return;
        projectGroup=group;
        var panel=Get<StackPanel>("ProjectPage");
        panel.IsEnabled=false;
        Notice("");
        Get<TextBlock>("ProjectStatus").Text="프로젝트 확인 중…";
        Get<Grid>("ProjectPager").Visibility=Visibility.Collapsed;
        Get<StackPanel>("ProjectList").Children.Clear();
        Get<TextBlock>("ProjectHeading").Text="프로젝트";
        Get<TextBlock>("ProjectHeading").ToolTip=null;
        foreach(var key in new[]{"ChatTotal","NoteTotal","ExcludedTotal"})Get<TextBlock>(key).Text="—";
        var input=new {sid=current==null?null:current.sid,group,page,query=projectQuery};
        Request("project",r=>{
            panel.IsEnabled=true;
            if(!Editing)return;
            projectData=r.error==null?r:null;
            if(r.error!=null){Get<TextBlock>("ProjectStatus").Text=r.error;return;}
            RenderProject(r);
        },input);
    }
    void RenderProject(Reply r) {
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
        Get<TextBlock>("ProjectStatus").Text=(r.matched==0?"일치하는 채팅 없음":"최근 활동순  ·  "+r.matched+"개")+"     "+r.checkedAt+" 조회";
        foreach(var row in r.projectRows)AddProjectRow(row);
        Get<Grid>("ProjectPager").Visibility=r.pages>1?Visibility.Visible:Visibility.Collapsed;
        Get<Button>("ProjectPrev").IsEnabled=r.page>0;
        Get<Button>("ProjectNext").IsEnabled=r.page+1<r.pages;
        Get<TextBlock>("ProjectNumber").Text=(r.page+1)+" / "+r.pages;
    }
    void AddProjectRow(ProjectRow row) {
        var stack=new StackPanel { Margin=new Thickness(0,10,0,7) };
        var line=new DockPanel();
        double fraction=row.window.HasValue && row.used.HasValue?(double)row.used.Value/row.window.Value:-1;
        var percent=new TextBlock {Text=fraction<0?"—":fraction.ToString("P1",System.Globalization.CultureInfo.GetCultureInfo("ko-KR")),
                                  FontWeight=FontWeights.SemiBold,Margin=new Thickness(8,0,0,0)};
        percent.SetResourceReference(TextBlock.ForegroundProperty,"Accent");
        DockPanel.SetDock(percent,Dock.Right);
        line.Children.Add(percent);
        line.Children.Add(new TextBlock {Text=(row.selected?"●  ":"")+row.title,ToolTip=row.title+" · "+row.suffix,
            TextTrimming=TextTrimming.CharacterEllipsis,FontWeight=FontWeights.SemiBold});
        stack.Children.Add(line);
        var track=new Border {Height=5,CornerRadius=new CornerRadius(3),Margin=new Thickness(0,7,0,5)};
        track.SetResourceReference(Border.BackgroundProperty,"Track");
        if(fraction>0) {
            var fill=new Border {CornerRadius=new CornerRadius(3),HorizontalAlignment=HorizontalAlignment.Left,
                                 Background=Gradient("#3889EB","#13B89B")};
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
        Get<StackPanel>("ProjectList").Children.Add(stack);
    }
 }
}
