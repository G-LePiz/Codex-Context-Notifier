using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace ContextNotifier {
 public sealed class ArchiveItem {
    public string id,title;
    public bool excluded;
    public int age;
 }
 public sealed class Handoff {
    public string stamp,body;
 }
 public sealed partial class Reply {
    public ArchiveItem[] planned,blocked;
    public ArchiveItem selectedChat;
    public int archiveDays;
    public bool archiveEnabled;
    public Handoff[] notes;
 }
 public partial class Tray {
    Reply chatList;
    int chatPage;
    string chatView;
    const int RowsPerPage=5;
    void InitChats() {
        Click("ChatsTab",()=>{
            if(updating || setting==null)return;
            Page("Chats");
            LoadChats("Plan",null);
        });
        foreach(var key in new[]{"Plan","Blocked","Notes"})
            Click(key,()=>LoadChats(key,null));
        Click("RefreshChats",()=>LoadChats(chatView,null));
        Click("Protect",()=>{if(chatList!=null && chatList.selectedChat!=null)LoadChats(chatView,chatList.selectedChat);});
        Click("PrevPage",()=>{chatPage--;RenderChats();});
        Click("NextPage",()=>{chatPage++;RenderChats();});
    }
    void LoadChats(string view,ArchiveItem change) {
        if(updating || setting==null)return;
        if(chatView!=view || change==null)chatPage=0;
        chatView=view;
        chatList=null;
        Notice("");
        Get<StackPanel>("ChatRows").Children.Clear();
        Get<TextBlock>("ChatTarget").Text=current==null?"채팅을 선택하세요":current.title;
        Get<TextBlock>("ChatHelp").Text="";
        Get<TextBlock>("PageNumber").Text="";
        foreach(var name in new[]{"Plan","Blocked","Notes"}) {
            Get<Button>(name).SetResourceReference(Control.ForegroundProperty,view==name?"Accent":"Muted");
        }
        foreach(var key in new[]{"PrevPage","NextPage","Protect"})Get<Button>(key).IsEnabled=false;
        Get<Button>("Protect").Visibility=view=="Notes"?Visibility.Collapsed:Visibility.Visible;
        Get<TextBlock>("ListInfo").Text="기록 확인 중…";
        var input=new { sid=current==null?null:current.sid,notes=view=="Notes",
                        target=change==null?null:change.id,exclude=change!=null && !change.excluded };
        Get<StackPanel>("ChatsPage").IsEnabled=false;
        Request("chats",r=>{
            Get<StackPanel>("ChatsPage").IsEnabled=true;
            if(!Editing)return;
            if(r.error!=null) {
                Get<TextBlock>("ListInfo").Text=r.error;
                Get<Button>("Protect").Visibility=Visibility.Collapsed;
                return;
            }
            chatList=r;
            RenderChats();
        },input);
    }
    void RenderChats() {
        if(chatList==null)return;
        bool notes=chatView=="Notes", blocked=chatView=="Blocked";
        var items=blocked?chatList.blocked:chatList.planned;
        var rows=Get<StackPanel>("ChatRows").Children;
        rows.Clear();
        int count=notes?chatList.notes.Length:items.Length;
        int pages=notes?count:(count+RowsPerPage-1)/RowsPerPage;
        chatPage=Math.Max(0,Math.Min(chatPage,pages-1));
        Get<Button>("PrevPage").IsEnabled=chatPage>0;
        Get<Button>("NextPage").IsEnabled=chatPage+1<pages;
        Get<TextBlock>("PageNumber").Text=pages==0?"목록이 비어 있습니다":(chatPage+1)+" / "+pages;
        if(notes) {
            Get<TextBlock>("ListInfo").Text="저장된 작업 인수인계  ·  "+count+"건";
            Get<TextBlock>("ChatHelp").Text="이 채팅에 ‘작업 인수인계’를 보내세요. 요청한 요약만 최근 5건까지 이 PC에 저장합니다.";
            if(count==0)return;
            var note=chatList.notes[chatPage];
            rows.Add(new TextBlock { Text=note.stamp.Replace("T"," "),Style=(Style)win.Resources["Quiet"] });
            rows.Add(new TextBlock { Text=note.body,TextWrapping=TextWrapping.Wrap,LineHeight=21,Margin=new Thickness(0,9,0,0) });
            return;
        }
        var selected=chatList.selectedChat;
        Get<Button>("Protect").Content=selected.excluded?"이 채팅의 제외 해제":"이 채팅 자동 보관 제외";
        Get<Button>("Protect").IsEnabled=true;
        Get<TextBlock>("ListInfo").Text="자동 보관 "+(chatList.archiveEnabled?"켜짐":"꺼짐")+"  ·  "+
            chatList.archiveDays+"일 기준  ·  "+(blocked?"제외 ":"후보 ")+count+"개";
        Get<TextBlock>("ChatHelp").Text="저장된 기간 기준의 미리보기입니다. 보관 직전에 고정·작업 상태를 다시 확인합니다.\n제외와 해제는 즉시 적용되며 여기서 보관하지 않습니다.";
        for(int i=chatPage*RowsPerPage;i<Math.Min(count,(chatPage+1)*RowsPerPage);i++) {
            var item=items[i];
            var row=new DockPanel { Margin=new Thickness(0,6,0,6) };
            var toggle=new Button { Content=blocked?"해제":"제외",VerticalAlignment=VerticalAlignment.Center,
                Padding=new Thickness(12,7,12,7),Margin=new Thickness(8,0,0,0) };
            toggle.SetResourceReference(Control.BackgroundProperty,"Card");
            WireHover(toggle);
            toggle.Click+=delegate {LoadChats(chatView,item);};
            DockPanel.SetDock(toggle,Dock.Right);
            row.Children.Add(toggle);
            var detail=new StackPanel();
            detail.Children.Add(new TextBlock {Text=item.title,ToolTip=item.title,TextTrimming=TextTrimming.CharacterEllipsis});
            detail.Children.Add(new TextBlock {Text=item.age+"일 전  ·  "+item.id.Substring(Math.Max(0,item.id.Length-6)),
                Style=(Style)win.Resources["Quiet"],Margin=new Thickness(0,3,0,0)});
            row.Children.Add(detail);
            rows.Add(row);
        }
    }
 }
}
