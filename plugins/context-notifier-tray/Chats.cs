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
    public string stamp,body,title;
    public long noteId;
    public bool pinned,atRisk;
 }
 public sealed partial class Reply {
    public ArchiveItem[] planned,blocked;
    public ArchiveItem selectedChat;
    public int archiveDays;
    public bool archiveEnabled;
    public Handoff[] notes;
    public int total,page,retention;
    public bool library,recommend;
 }
 public partial class Tray {
    Reply chatList;
    int chatPage;
    string chatView,noteScope="chat",noteQuery="";
    bool ConfirmNote(string message) {
        modal=true;
        try {return MessageBox.Show(win,message,"작업 인수인계",MessageBoxButton.YesNo,
                 MessageBoxImage.Question,MessageBoxResult.No)==MessageBoxResult.Yes;}
        finally {modal=false;}
    }
    void MoveNote(int step) {
        chatPage+=step;
        if(chatList.library)LoadChats("Notes",null,"",chatPage);
        else RenderChats();
    }
    const int RowsPerPage=5;
    void InitChats() {
        Click("ChatsTab",()=>{
            if(updating || setting==null)return;
            Page("Chats");
            LoadChats("Plan",null);
        });
        foreach(var key in new[]{"Plan","Blocked","Audit","Notes"})
            Click(key,()=>LoadChats(key,null));
        Click("RefreshChats",()=>LoadChats(chatView,null));
        Click("Protect",()=>{if(chatList!=null && chatList.selectedChat!=null)LoadChats(chatView,chatList.selectedChat);});
        Click("PrevPage",()=>MoveNote(-1));
        Click("NextPage",()=>MoveNote(1));
        foreach(var key in new[]{"ThisChat","ThisProject","ThisAccount"})
            Click(key,()=>{
                noteScope=key=="ThisChat"?"chat":key=="ThisProject"?"project":"account";
                Get<TextBox>("NoteQuery").Text=noteQuery="";
                LoadChats("Notes",null);
            });
        Click("FindNote",()=>{noteQuery=Get<TextBox>("NoteQuery").Text;LoadChats("Notes",null);});
        Click("Recommend",()=>Toggle("Recommend",!On("Recommend")));
        Click("CopyNote",()=>{
            try {Clipboard.SetText(chatList.notes[0].body);Notice("요약을 복사했습니다.");}
            catch(System.Runtime.InteropServices.ExternalException){Notice("클립보드가 사용 중입니다.");}
        });
        Click("PinNote",()=>{
            bool pinned=chatList.notes[0].pinned;
            if(pinned && chatList.notes[0].atRisk && !ConfirmNote("고정을 해제하면 보관 한도를 초과한 요약이 삭제됩니다. 계속할까요?"))return;
            LoadChats("Notes",null,pinned?"unpin":"pin");
        });
        Click("DeleteNote",()=>{
            if(ConfirmNote("이 요약을 영구 삭제할까요? 채팅은 유지됩니다."))LoadChats("Notes",null,"delete",chatPage);
        });
        Click("SaveNotes",()=>{
            int days;
            if(!Int32.TryParse(Get<TextBox>("Retention").Text,out days)||days<0||days>365){
                Notice("보관 기간은 0~365일입니다.");return;
            }
            if(days>0 && days!=chatList.retention && !ConfirmNote("모든 프로젝트에서 "+days+"일이 지난 미고정 요약을 즉시 삭제할까요?"))return;
            LoadChats("Notes",null,"settings",chatPage,days);
        });
    }
    void LoadChats(string view,ArchiveItem change,string operation="",int page=0,int retention=0) {
        if(updating || setting==null)return;
        if(chatView!=view || change==null)chatPage=0;
        long noteId=chatList!=null && chatList.library && chatList.notes.Length>0?chatList.notes[0].noteId:0;
        if(view!="Notes"){
            noteScope="chat";
            Get<TextBox>("NoteQuery").Text=noteQuery="";
        }
        Get<StackPanel>("Library").Visibility=Get<StackPanel>("NoteSettings").Visibility=Visibility.Collapsed;
        chatView=view;
        chatList=null;
        Notice("");
        Get<StackPanel>("ChatRows").Children.Clear();
        Get<TextBlock>("ChatTarget").Text=current==null?"채팅을 선택하세요":current.title;
        Get<TextBlock>("ChatHelp").Text="";
        Get<TextBlock>("PageNumber").Text="";
        foreach(var name in new[]{"Plan","Blocked","Audit","Notes"}) {
            Get<Button>(name).SetResourceReference(Control.ForegroundProperty,view==name?"Accent":"Muted");
        }
        foreach(var key in new[]{"PrevPage","NextPage","Protect"})Get<Button>(key).IsEnabled=false;
        Get<Button>("Protect").Visibility=(view=="Notes" || view=="Audit")?Visibility.Collapsed:Visibility.Visible;
        Get<TextBlock>("ListInfo").Text="기록 확인 중…";
        var input=new { sid=current==null?null:current.sid,notes=view=="Notes",audit=view=="Audit",
                        scope=noteScope,query=noteQuery,page,operation,noteId,retention,recommend=On("Recommend"),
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
            if(r.library) {
                chatPage=r.page;
                Toggle("Recommend",r.recommend);
                Get<TextBox>("Retention").Text=r.retention.ToString();
                Get<StackPanel>("Library").Visibility=Get<StackPanel>("NoteSettings").Visibility=Visibility.Visible;
                Get<DockPanel>("QueryRow").Visibility=noteScope=="chat"?Visibility.Collapsed:Visibility.Visible;
                Get<System.Windows.Controls.Primitives.UniformGrid>("NoteActions").Visibility=r.total>0?Visibility.Visible:Visibility.Collapsed;
                foreach(var key in new[]{"ThisChat","ThisProject","ThisAccount"})
                    Get<Button>(key).SetResourceReference(Control.ForegroundProperty,
                        key==("This"+(noteScope=="chat"?"Chat":noteScope=="project"?"Project":"Account"))?"Accent":"Muted");
                if(operation=="settings")Notice("인수인계 설정을 적용했습니다.");
            }
            chatList=r;
            RenderChats();
        },input);
    }
    void RenderChats() {
        if(chatList==null)return;
        bool notes=chatView=="Notes" || chatView=="Audit", blocked=chatView=="Blocked";
        var items=blocked?chatList.blocked:chatList.planned;
        var rows=Get<StackPanel>("ChatRows").Children;
        rows.Clear();
        int count=chatList.library?chatList.total:notes?chatList.notes.Length:items.Length;
        int pages=notes?count:(count+RowsPerPage-1)/RowsPerPage;
        chatPage=Math.Max(0,Math.Min(chatPage,pages-1));
        Get<Button>("PrevPage").IsEnabled=chatPage>0;
        Get<Button>("NextPage").IsEnabled=chatPage+1<pages;
        Get<TextBlock>("PageNumber").Text=pages==0?"목록이 비어 있습니다":(chatPage+1)+" / "+pages;
        if(notes) {
            Get<TextBlock>("ListInfo").Text=(chatView=="Audit"?"자동 보관 처리 내역  ·  ":"저장된 작업 인수인계  ·  ")+count+"건";
            Get<TextBlock>("ChatHelp").Text=chatView=="Audit"?"복원은 Codex 설정 → 보관된 채팅에서 가능합니다.":
                "‘작업 인수인계’로 저장합니다. 미고정 요약은 채팅별 최근 5건까지 유지합니다.";
            if(count==0)return;
            var note=chatList.notes[chatList.library?0:chatPage];
            Get<Button>("PinNote").Content=note.pinned?"고정 해제":"고정";
            if(note.title!=null)rows.Add(new TextBlock { Text=(note.pinned?"★ ":"")+note.title,TextWrapping=TextWrapping.Wrap,FontWeight=FontWeights.SemiBold });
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
