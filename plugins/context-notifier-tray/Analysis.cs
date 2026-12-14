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
    public long? minutes, turns, spike, spikeAt;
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
        });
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
    string Estimate() {
        if(delayed)return "조회 지연";
        if(graphError!=null)return "기록 확인 필요";
        if(report==null)return graphBusy?"분석 중…":"측정 대기";
        if(report.graphs==null)return "본체 0.9.0 필요";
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
        if(mini.Resources.Contains("Tint")) {
            Label("Estimate").Text="압축까지 · 추정   "+estimate;
            Label("Jump").Text=jump;
            bool reposition=mini.IsVisible && (Label("Jump").Visibility==Visibility.Visible)!=(jump!="");
            Label("Jump").Visibility=jump==""?Visibility.Collapsed:Visibility.Visible;
            if(reposition)PositionMini();
            RenderPeriod(mini,index,modernGraph);
        }
        if(!analysisOpen)return;
        Get<TextBlock>("Prediction").Text=estimate;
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
