using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Media;

namespace ContextNotifier {
 public sealed class CompactEntry {
    public long stamp;
    public long? before, after;
 }
 public sealed partial class Reply {
    public double[][][] graphs;
    public CompactEntry[] entries;
    public long? minutes, turns, spike, spikeAt, remaining, budget, measured, averageGrowth;
    public long forecastStamp;
    public int intervals;
    public bool compactTarget, prepareHandoff, handoffAvailable;
    public string confidence;
 }
 public partial class Tray {
    Reply report;
    bool analysisOpen;
    int period=2;
    readonly string[] periods={"1시간","6시간","24시간","7일"};
    readonly string[] middle={"30분","3시간","12시간","3일 12시간"};
    readonly int[] spans={3600,21600,86400,604800};

    void InitAnalysis() {
        Click("Analyze",()=>{
            analysisOpen=!analysisOpen;
            Get<TextBlock>("AnalyzeAction").Text=analysisOpen?"접기":"보기";
            Get<StackPanel>("Analysis").Visibility=analysisOpen?Visibility.Visible:Visibility.Collapsed;
            if(analysisOpen)LoadGraph(current);
            else Get<Canvas>("Chart").Children.Clear();
        });
        Click("CopyHandoff",()=>{
            if(!CanHandoff())return;
            try {
                Clipboard.SetText("작업 인수인계");
                Notice("‘작업 인수인계’를 복사했습니다. 선택한 채팅에 붙여넣고 보내세요.");
            } catch(System.Runtime.InteropServices.ExternalException) { Notice("클립보드가 사용 중입니다."); }
        });
        Click("OpenHandoff",()=>{if(CanHandoff())OpenEditor(true);});
        foreach(var panel in new[]{win,mini}) {
            var row=(UniformGrid)panel.FindName("Periods");
            for(int i=0;i<4;i++) {
                int index=i;
                var button=new Button { Content=periods[i], Margin=new Thickness(2,0,2,0), Padding=new Thickness(0,6,0,6) };
                button.Click+=(s,e)=>{e.Handled=true;period=index;DrawGraph();};
                row.Children.Add(button);
            }
        }
    }
    bool CanHandoff() {
        return !delayed && current!=null && current.sid==graphSid && report!=null && report.handoffAvailable;
    }
    bool StaleForecast() {
        return report!=null && report.forecastStamp>0 &&
            DateTimeOffset.UtcNow.ToUnixTimeSeconds()-report.forecastStamp>900;
    }
    string TargetName() {
        return report!=null && report.budget.HasValue && !report.compactTarget?"컨텍스트 한도":"예상 압축 기준";
    }
    void DrawRunway() {
        bool available=!delayed && report!=null && report.budget.HasValue;
        bool pending=available && current!=null && current.used!=report.measured;
        Get<TextBlock>("ForecastHeading").Text=TargetName()+"까지 · 추정";
        var detail=Get<TextBlock>("ForecastDetail");
        detail.Text=available?"잔여 "+Num(report.remaining)+" / "+Num(report.budget)+" 토큰":"";
        if(available) {
            if(pending)detail.Text+="\n새 측정값 반영 대기 중";
            else if(StaleForecast())detail.Text+="\n마지막 측정 후 15분 경과";
            else if(report.averageGrowth.HasValue)
                detail.Text+="\n최근 "+report.intervals+"회 평균  +"+Num(report.averageGrowth)+" 토큰/요청";
            if(!pending && !StaleForecast() && report.confidence!="미확인")
                detail.Text+="\n예측 신뢰도  "+report.confidence;
        }
        var hint=Get<TextBlock>("HandoffHint");
        bool recommend=CanHandoff() && available && !pending && !StaleForecast() && report.prepareHandoff;
        hint.Visibility=recommend?Visibility.Visible:Visibility.Collapsed;
        hint.Text=recommend?"인수인계 준비 권장 · 명령을 복사한 뒤 이 채팅에서 보내세요.":"";
        Get<UniformGrid>("HandoffActions").Visibility=CanHandoff()?Visibility.Visible:Visibility.Collapsed;
    }
    string Estimate() {
        if(delayed)return "조회 지연";
        if(graphError!=null)return "기록 확인 필요";
        if(report==null)return graphBusy?"분석 중…":"측정 대기";
        if(report.graphs==null)return "본체 0.9.0 필요";
        if(StaleForecast())return "새 측정 대기";
        if(report.remaining==0)return "기준 도달";
        if(!report.minutes.HasValue && !report.turns.HasValue)return "추정할 기록이 부족합니다";
        var m=report.minutes;
        string time=!m.HasValue?"시간 —":m==0?"기준 도달":m<60?m+"분":m<1440?
            (m/60)+"시간 "+(m%60)+"분":(m/1440)+"일 "+(m%1440/60)+"시간";
        return time+"  ·  대화 "+(report.turns.HasValue?Num(report.turns)+"회":"—");
    }
    void DrawGraph() {
        bool modernGraph=report!=null && report.graphs!=null;
        int index=modernGraph?period:2;
        if(modernGraph)points=report.graphs[index];
        string jump=modernGraph && !delayed && report.spike.HasValue?
            "급증 감지  ·  "+DateTimeOffset.FromUnixTimeSeconds(report.spikeAt.Value).ToLocalTime().ToString("HH:mm")+
            "  +"+Num(report.spike)+" 토큰":"";
        string estimate=Estimate();
        if(previewActive && mini.Resources.Contains("Tint")) {
            Label("Estimate").Text=(report!=null && report.budget.HasValue && !report.compactTarget?"한도까지":"압축까지")+" · 추정   "+estimate;
            Label("Jump").Text=jump;
            bool reposition=mini.IsVisible && (Label("Jump").Visibility==Visibility.Visible)!=(jump!="");
            Label("Jump").Visibility=jump==""?Visibility.Collapsed:Visibility.Visible;
            if(reposition)PositionMini();
            RenderPeriod(mini,index,modernGraph);
        }
        if(!analysisOpen)return;
        Get<TextBlock>("Prediction").Text=estimate;
        DrawRunway();
        var spike=Get<TextBlock>("Spike");
        spike.Text=jump;
        spike.Visibility=jump==""?Visibility.Collapsed:Visibility.Visible;
        RenderPeriod(win,index,modernGraph);
        var list=Get<StackPanel>("Events").Children;
        list.Clear();
        if(!modernGraph || report.entries.Length==0) {
            list.Add(new TextBlock {Text=modernGraph?"이 기간에 압축 기록이 없습니다":estimate,
                Style=(Style)win.Resources["Quiet"],Margin=new Thickness(0,8,0,0)});
            return;
        }
        foreach(var entry in report.entries) {
            var when=DateTimeOffset.FromUnixTimeSeconds(entry.stamp).ToLocalTime().ToString("MM.dd  HH:mm");
            var line=new Grid {Margin=new Thickness(0,12,0,0)};
            line.Children.Add(new TextBlock {Text=when,Style=(Style)win.Resources["Quiet"]});
            line.Children.Add(new TextBlock {Text=Num(entry.before)+"  →  "+Num(entry.after),
                FontWeight=FontWeights.SemiBold,HorizontalAlignment=HorizontalAlignment.Right});
            list.Add(line);
        }
    }
    void RenderPeriod(Window panel,int index,bool enabled) {
        var row=(UniformGrid)panel.FindName("Periods");
        for(int i=0;i<4;i++) {
            var button=(Button)row.Children[i];
            button.IsEnabled=enabled || i==2;
            button.Background=i==index?(Brush)panel.Resources["Line"]:Brushes.Transparent;
            button.SetResourceReference(Control.ForegroundProperty,i==index?(panel==mini?"Tint":"Accent"):"Muted");
        }
        ((TextBlock)panel.FindName("StartAxis")).Text=periods[index]+" 전";
        ((TextBlock)panel.FindName("MiddleAxis")).Text=middle[index]+" 전";
        Plot(panel,spans[index]);
    }
 }
}
