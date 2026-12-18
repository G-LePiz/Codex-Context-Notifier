using System;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Runtime.InteropServices;

namespace ContextNotifier {
 public partial class Tray {
    const string LinkOwner="컨텍스트 알림 · Codex Context Notifier";
    string desktopFolder=Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
    string menuFolder=Environment.GetFolderPath(Environment.SpecialFolder.Programs);

    static string LinkPath(string folder) {
        if(String.IsNullOrEmpty(folder) || !Path.IsPathRooted(folder))throw new IOException();
        return Path.Combine(folder,"컨텍스트 알림.lnk");
    }
    // Python launches the current sources even after the WPF executable is replaced.
    void Link(string folder) {
        string exe=Path.Combine(Path.GetDirectoryName(python),"pythonw.exe");
        string script=Path.Combine(dir,"tray.pyw");
        if(!File.Exists(exe) || !File.Exists(script))throw new FileNotFoundException();
        string path=LinkPath(folder);
        Directory.CreateDirectory(folder);
        if(File.Exists(path) && (File.GetAttributes(path)&FileAttributes.ReparsePoint)!=0)
            throw new IOException();
        dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell",true));
        try {
            dynamic link=shell.CreateShortcut(path);
            try {
                if(File.Exists(path) && link.Description!=LinkOwner)throw new IOException();
                link.TargetPath=exe;
                link.Arguments="-I -B \""+script+"\"";
                link.WorkingDirectory=dir;
                link.IconLocation=Path.Combine(dir,"ContextNotifier.ico")+",0";
                link.Description=LinkOwner;
                link.Save();
                if(!File.Exists(path))throw new IOException();
            } finally { Marshal.FinalReleaseComObject((object)link); }
        } finally { Marshal.FinalReleaseComObject((object)shell); }
    }
    void RegisterMenuOnce(string testMarker=null) {
        try {
            var marker=testMarker??Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                    "ContextNotifier","menu-created.txt");
            if(File.Exists(marker))return;
            Link(menuFolder);
            Directory.CreateDirectory(Path.GetDirectoryName(marker));
            File.WriteAllText(marker,"1");
        } catch(Exception) { /* Manual registration remains available. */ }
    }
    string launchStatus;
    void DisplayLaunch(string state) {
        launchStatus=state;
        var status=Get<TextBlock>("LaunchState");
        status.Text=state=="ok"?"정상 등록":state=="off"?"꺼짐":state=="blocked"?"Windows에서 차단":
                    state=="stale"?"경로 복구 필요":"확인 필요";
        status.SetResourceReference(TextBlock.ForegroundProperty,state=="ok"?"Accent":"Muted");
        PaintLaunch();
    }
    void PaintLaunch(bool links=true) {
        if(!Get<StackPanel>("GeneralPage").IsVisible)return;
        if(links)try {
            Get<Button>("DesktopLink").Content=File.Exists(LinkPath(desktopFolder))?"다시 만들기":"생성";
            Get<Button>("MenuLink").Content=File.Exists(LinkPath(menuFolder))?"다시 등록":"등록";
        } catch(IOException) {}
        Get<TextBlock>("WidgetState").Text=!options.widget?"위젯 꺼짐":
            widget!=null && widget.IsVisible && widget.Opacity>0?
                (activeWidgetMode!=options.widgetMode?"기본형 표시 중 · 공간 부족":
                 activeWidgetMode==2?"확장형 표시 중":activeWidgetMode==1?"추천형 표시 중":"기본형 표시 중"):
            icon.Visible?"숫자 아이콘 사용 중":"표시 대기";
    }
    void MakeLink(string folder,string label) {
        try {
            Link(folder);
            PaintLaunch();
            Notice(label+"에 바로가기를 만들었습니다.");
        } catch(Exception) { Notice("같은 이름의 파일 또는 폴더 권한을 확인하세요."); }
    }
    void InitLaunch() {
        Get<StackPanel>("GeneralPage").IsVisibleChanged+=delegate { PaintLaunch(); };
        Click("DesktopLink",()=>MakeLink(desktopFolder,"바탕화면"));
        Click("MenuLink",()=>MakeLink(menuFolder,"시작 메뉴"));
        Click("RepairLaunch",()=>{
            ResetPlacement();
            if(widget!=null)LocateWidget();
            Request("repair",r=>{
                DisplayLaunch(r.launchState);
                Notice(launchStatus=="ok"?"자동 실행 경로 확인 완료 · 위젯 재배치 요청됨":
                    launchStatus=="off"?"자동 실행은 꺼져 있습니다. 켜려면 로그인 시 실행을 켜고 저장하세요.":
                    launchStatus=="blocked"?"Windows 설정 → 앱 → 시작 프로그램에서 허용하세요.":
                    "자동 실행 경로를 확인하지 못했습니다.");
            });
        });
    }
 }
}
