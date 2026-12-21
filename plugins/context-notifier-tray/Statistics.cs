using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Controls.Primitives;

namespace ContextNotifier {
 public sealed class EfficiencyData {
    public double? cachePct;
    public long? average,peak,meanChange;
    public string busiest;
    public int compactions,pairs;
 }
 public sealed class ChatShare {
    public string code,title,trend;
    public long tokens,average;
    public int compactions;
    public bool handoff,archived;
    public double share;
    public double? cachePct;
 }
 public sealed class UsageAnalysis {
    public string baseline;
    public string[] comparison,tips;
    public ChatShare[] ranking;
 }
 public sealed class SettingShare {
    public string name;
    public long tokens;
    public double pct;
 }
 public sealed class RoutingStats {
    public SettingShare[] models,efforts;
    public int turns,compared,same,higher,lower,mixed,missing;
    public int? modelMatches, effortMatches, eligibleTurns, excludedTurns;
    public double? matchPct, eligiblePct;
    public string[] performance;
    public long eligible;
    public long[] scenario;
 }
 public sealed class TokenTotals {
    public RoutingStats routing;
    public UsageAnalysis analysis;
    public EfficiencyData efficiency;
    public string label,projectKey,weekly;
    public long[] bars;
    public long?[] values;
    public int chats,requests;
 }
 public sealed class TokenPeriod {
    public string first,last;
    public TokenTotals overall;
    public TokenTotals[] projects;
 }
 public sealed class Coverage {
    public int accountSkipped,accountEvidence,files,compressed,unavailable,duplicates,discontinuities,skipped;
 }
 public sealed partial class Reply {
    public TokenPeriod[] reports;
    public Coverage coverage;
 }
 public partial class Tray {
    const int StatRows=4;
    Reply statistics;
    int statsPeriod=1,statsPage,insightTab;
    readonly string[] insightTabs={"UsageView","CompareView","AdviceView","ModelView","WeekView"};
    TokenTotals statsFocus;
    bool StatsOpen {get {return Get<StackPanel>("Statistics").Visibility==Visibility.Visible;}}
    void InitStats() {
        Click("MatchJump",()=>{insightTab=3;DrawStats();Get<ScrollViewer>("PageScroll").ScrollToTop();});
        Click("OpenStats",()=>{
            if(StatsOpen){CloseStats();return;}
            if(Editing || modal)return;
            SetPicker(false,false);
            Get<StackPanel>("Overview").Visibility=Visibility.Collapsed;
            Get<StackPanel>("Statistics").Visibility=Visibility.Visible;
            ShowPage("사용 통계");
            Get<TextBlock>("StatsLabel").Text="돌아가기";
            LoadStats();
        });
        for(int i=0;i<6;i++){
            int index=i;
            Click("Stats"+i,()=>{statsPeriod=index;statsPage=0;if(insightTab==4 && index!=2 && index!=3)insightTab=0;DrawStats();});
        }
        for(int i=0;i<insightTabs.Length;i++) {
            int tab=i;
            Click(insightTabs[i],()=>{
                insightTab=tab;
                if(tab==4 && statsPeriod!=3){statsPeriod=2;statsPage=0;}
                DrawStats();
            });
        }
        Click("StatsReset",()=>{statsFocus=null;DrawStats();});
        Click("StatsPrev",()=>{statsPage--;DrawStats();});
        Click("StatsNext",()=>{statsPage++;DrawStats();});
    }
    void CloseStats() {
        ++generation;
        updating=false;
        statistics=null;statsFocus=null;insightTab=0;
        Get<StackPanel>("InsightRows").Children.Clear();
        Get<StackPanel>("StatsList").Children.Clear();
        Get<UniformGrid>("StatsBars").Children.Clear();
        Get<TextBlock>("StatsScope").Text="";
        Get<TextBlock>("StatsScope").ToolTip=null;
        Get<Button>("Reload").IsEnabled=true;
        ShowPage("컨텍스트");
        Get<TextBlock>("StatsLabel").Text="통계";
        Get<StackPanel>("Statistics").Visibility=Visibility.Collapsed;
        Get<StackPanel>("Overview").Visibility=Visibility.Visible;
        if(win.IsVisible)Refresh();
    }
    void LoadStats() {
        Notice("");
        statistics=null;statsFocus=null;statsPage=0;
        Get<Button>("Reload").IsEnabled=false;
        Get<StackPanel>("StatsBody").Visibility=Visibility.Collapsed;
        var message=Get<TextBlock>("StatsLoading");
        message.Text="이 PC의 사용량 기록을 집계하고 있습니다…";
        message.Visibility=Visibility.Visible;
        Request("statistics",r=>{
            if(!StatsOpen)return;
            Get<Button>("Reload").IsEnabled=true;
            if(r.reports==null || r.coverage==null){message.Text=r.error??"기록을 확인할 수 없습니다.";return;}
            statistics=r;
            message.Visibility=Visibility.Collapsed;
            Get<StackPanel>("StatsBody").Visibility=Visibility.Visible;
            DrawStats();
        },new {sid=selected,automatic=selected==null});
    }
    void StatMetric(string panel,string label,long? count,string part,long? subset) {
        var column=Get<StackPanel>(panel);
        column.Children.Clear();
        column.Children.Add(new TextBlock {Text=label,Style=(Style)win.Resources["Quiet"]});
        column.Children.Add(new TextBlock {Text=Num(count),FontSize=16,FontWeight=FontWeights.SemiBold,Margin=new Thickness(0,3,0,3)});
        column.Children.Add(new TextBlock {Text=part+"  "+Num(subset),Style=(Style)win.Resources["Quiet"]});
    }
    void DrawStats() {
        if(statistics==null)return;
        bool modern=statistics.reports.Length>=6;
        Get<Button>("Stats5").Visibility=modern?Visibility.Visible:Visibility.Collapsed;
        Get<UniformGrid>("StatsTabs").Columns=modern?3:5;
        if(statsPeriod>=statistics.reports.Length)statsPeriod=1;
        var periodData=statistics.reports[statsPeriod];
        if(statsFocus!=null) {
            var match=Array.Find(periodData.projects,p=>p.projectKey==statsFocus.projectKey);
            statsFocus=match??new TokenTotals {label=statsFocus.label,projectKey=statsFocus.projectKey,
                values=new long?[]{0,0,0,0,0},bars=new long[periodData.overall.bars.Length]};
        }
        var slice=statsFocus??periodData.overall;
        var jump=Get<Button>("MatchJump");
        var summary=Get<TextBlock>("MatchSummary");
        var routingSummary=slice.routing;
        jump.Visibility=routingSummary!=null && periodData.overall.analysis!=null?Visibility.Visible:Visibility.Collapsed;
        summary.Text=routingSummary!=null && routingSummary.matchPct.HasValue?routingSummary.matchPct.Value.ToString("0.#")+"%":"대기 중";
        Get<TextBlock>("MatchCount").Text=routingSummary==null || routingSummary.compared==0?"":Num(routingSummary.same)+" / "+Num(routingSummary.compared)+"건";
        jump.ToolTip=routingSummary==null?"":Num(routingSummary.same)+" / "+Num(routingSummary.compared)+"건 일치 · 추천 성과 보기";
        for(int i=0;i<6;i++){
            var tab=Get<Button>("Stats"+i);
            tab.SetResourceReference(Control.ForegroundProperty,i==statsPeriod?"SelectedInk":"Muted");
            if(i==statsPeriod)tab.SetResourceReference(Control.BackgroundProperty,"Accent");
            else tab.Background=Brushes.Transparent;
        }
        var scope=Get<TextBlock>("StatsScope");
        scope.Text=slice.label;scope.ToolTip=slice.label;
        Get<TextBlock>("StatsTotal").Text=Num(slice.values[0]);
        Get<TextBlock>("StatsDates").Text=periodData.first==periodData.last?periodData.first:periodData.first.Substring(5)+" – "+periodData.last.Substring(5);
        var coverage=statistics.coverage;
        bool partialData=coverage.unavailable+coverage.skipped+coverage.discontinuities>0;
        Get<TextBlock>("StatsActivity").Text="활성 채팅 "+Num(slice.chats)+"개   ·   사용량 기록 "+Num(slice.requests)+"건"+
            (partialData?"   ·   부분 집계":"");
        StatMetric("StatsInputs","입력",slice.values[1],"캐시",slice.values[3]);
        StatMetric("StatsOutputs","출력",slice.values[2],"추론",slice.values[4]);
        DrawBars(slice,DateTime.ParseExact(periodData.first,"yyyy-MM-dd",System.Globalization.CultureInfo.InvariantCulture));
        var e=slice.efficiency;
        DrawInsights(slice.analysis,periodData.overall.analysis!=null,slice.routing);
        if(insightTab==4)DrawWeek(slice.weekly);
        Get<StackPanel>("Efficiency").Visibility=modern && insightTab==0?Visibility.Visible:Visibility.Collapsed;
        Get<TextBlock>("CacheRate").Text="캐시 입력  "+(e!=null && e.cachePct.HasValue?e.cachePct.Value.ToString("0.0")+"%":"—");
        var info=Get<TextBlock>("EfficiencyInfo");
        info.Text=e==null?"이 기간에 확인된 기록이 없습니다.":
            "기록당 평균  "+Num(e.average)+" 토큰"+
            (e.busiest==null?"":"\n최다 사용  …"+e.busiest+"  ·  "+Num(e.peak)+" 토큰")+
            "\n실측 압축 "+e.compactions+"회  ·  전후 "+e.pairs+"쌍  ·  평균 변화 "+
            (e.meanChange>0?"+":"")+Num(e.meanChange);
        info.ToolTip="캐시 입력 비율은 전체 입력 중 캐시된 비중입니다.\n기록당 평균은 사용량 기록 기준입니다.\n압축 직후와 직전 처리 토큰 차이에는 새 작업도 포함됩니다.";
        var projects=periodData.projects;
        var rows=Get<StackPanel>("StatsList").Children;
        rows.Clear();
        Get<TextBlock>("StatsProjects").Text="프로젝트별 비중  ·  "+projects.Length+"개";
        Get<Button>("StatsReset").IsEnabled=statsFocus!=null;
        int pages=(projects.Length+StatRows-1)/StatRows;
        statsPage=Math.Max(0,Math.Min(statsPage,pages-1));
        for(int i=statsPage*StatRows;i<Math.Min((statsPage+1)*StatRows,projects.Length);i++)
            AddShare(projects[i],periodData.overall.values[0].Value);
        Get<Grid>("StatsPages").Visibility=pages>1?Visibility.Visible:Visibility.Collapsed;
        Get<Button>("StatsPrev").IsEnabled=statsPage>0;
        Get<Button>("StatsNext").IsEnabled=statsPage+1<pages;
        Get<TextBlock>("StatsIndex").Text=(statsPage+1)+" / "+pages;
        var c=statistics.coverage;
        var footer=Get<TextBlock>("StatsCoverage");
        footer.Text=(selected==null?"이 PC · 최근 활동 계정":"이 PC · 고정 채팅 계정")+"  ·  "+statistics.checkedAt+" 집계";
        if(c.accountSkipped>0)footer.Text=footer.Text.Replace("최근 활동 계정",
            c.accountEvidence>0?"최근 대화 대조":"화면 대조 계정");
        if(c.compressed>0)footer.Text+="  ·  압축 기록 "+c.compressed+"개 포함";
        if(partialData) {
            footer.Text+="\n부분 집계";
            if(c.unavailable>0)footer.Text+="  ·  파일 미확인 "+c.unavailable+"개";
            if(c.discontinuities>0)footer.Text+="  ·  누적 불연속 "+c.discontinuities+"건";
            if(c.skipped>0)footer.Text+="  ·  제외 "+c.skipped+"건";
        }
        string evidence=c.accountEvidence>0?"최근 대화 "+c.accountEvidence+"개의 계정과 사용자가 일치합니다.":"화면과 최근 입력의 계정·사용자가 일치합니다.";
        footer.ToolTip=(c.accountSkipped>0?"계정 확인에서 최근 입력 "+c.accountSkipped+"건을 건너뛰었습니다. "+evidence+"\n":"")+"로컬 기록 조사 · 파일 "+c.files+"개 확인 · 중복 "+c.duplicates+"건 제외";
    }
    TextBlock InsightLine(string text,bool accent=false) {
        var line=new TextBlock {Text=text,TextWrapping=TextWrapping.Wrap,LineHeight=20,Margin=new Thickness(0,2,0,3)};
        if(accent) {
            line.SetResourceReference(TextBlock.ForegroundProperty,"Accent");
            line.FontWeight=FontWeights.SemiBold;
        } else line.Style=(Style)win.Resources["Quiet"];
        return line;
    }
    void AddDistribution(UIElementCollection rows,string title,SettingShare[] shares,int compared=0) {
        if(compared==0)rows.Add(InsightLine(title+"  ·  처리 토큰 비중",true));
        foreach(var share in shares) {
            var line=new DockPanel {Margin=new Thickness(0,4,0,6)};
            line.Children.Add(new TextBlock {Text=share.name,Width=67});
            var value=new TextBlock {Text=Num(share.tokens)+(compared>0?" / "+Num(compared):"")+"   "+share.pct.ToString("0.0")+"%",FontSize=13,Margin=new Thickness(9,0,0,0)};
            DockPanel.SetDock(value,Dock.Right); line.Children.Add(value);
            var track=new Grid {Height=6,VerticalAlignment=VerticalAlignment.Center};
            double pct=Math.Min(100,Math.Max(0,share.pct));
            track.ColumnDefinitions.Add(new ColumnDefinition{Width=new GridLength(pct,GridUnitType.Star)});
            track.ColumnDefinitions.Add(new ColumnDefinition{Width=new GridLength(100-pct,GridUnitType.Star)});
            var back=new Border{CornerRadius=new CornerRadius(3)};
            back.SetResourceReference(Border.BackgroundProperty,"Track");
            Grid.SetColumnSpan(back,2); track.Children.Add(back);
            var fill=new Border{CornerRadius=new CornerRadius(3)};
            fill.SetResourceReference(Border.BackgroundProperty,share.name=="미확인"?"Muted":"Accent");
            track.Children.Add(fill); line.Children.Add(track); rows.Add(line);
        }
    }
    void DrawWeek(string text) {
        var rows=Get<StackPanel>("InsightRows").Children;
        if(String.IsNullOrEmpty(text)) {
            rows.Add(InsightLine("이 주에 확인된 프로젝트 기록이 없습니다."));
            return;
        }
        foreach(string line in text.Split('\n')) {
            if(line.Length==0)continue;
            bool title=line.StartsWith("주간 리포트") || line.StartsWith("직전 주 비교") || line.StartsWith("제안");
            rows.Add(InsightLine(line,title));
        }
        var copy=new Button {Content="주간 리포트 복사",Margin=new Thickness(0,8,0,10),Padding=new Thickness(6,8,6,8),
            ToolTip="채팅 제목과 프로젝트 이름은 포함하지 않습니다."};
        copy.SetResourceReference(Control.BackgroundProperty,"Card");
        WireHover(copy);
        copy.Click+=(s,e)=>{
            try { Clipboard.SetText(text.Replace("\n","\r\n")); Notice("주간 리포트를 복사했습니다."); }
            catch(System.Runtime.InteropServices.ExternalException) { Notice("클립보드가 사용 중입니다."); }
        };
        rows.Add(copy);
    }
    void DrawRouting(UIElementCollection rows, RoutingStats r) {
        if(r==null || r.models.Length==0) {
            rows.Add(InsightLine("이 기간에 확인된 모델 사용 기록이 없습니다."));return;
        }
        AddDistribution(rows,"모델",r.models);
        AddDistribution(rows,"추론 수준",r.efforts);
        var block=new StackPanel();
        var card=new Border{Child=block,Padding=new Thickness(12,9,12,10),Margin=new Thickness(0,9,0,5),CornerRadius=new CornerRadius(12)};
        card.SetResourceReference(Border.BackgroundProperty,"Card");rows.Add(card);
        if(!r.matchPct.HasValue) {
            block.Children.Add(InsightLine("추천 일치율  ·  집계 대기",true));
            block.Children.Add(InsightLine("추천을 켜고 새 요청을 완료하면 비교가 시작됩니다. 과거 기록의 추천은 추측하지 않습니다."));
            return;
        }
        block.Children.Add(InsightLine("추천 일치율  "+r.matchPct.Value.ToString("0.0")+"%    "+Num(r.same)+" / "+Num(r.compared)+"건",true));
        block.Children.Add(InsightLine("추천보다 높음 "+Num(r.higher)+"  ·  낮음 "+Num(r.lower)+"  ·  혼합 "+Num(r.mixed)));
        block.Children.Add(InsightLine("식별된 요청 "+Num(r.turns)+"건 중 추천이 연결된 요청 기준"));
        bool breakdown=r.compared>0 && r.modelMatches.HasValue && r.effortMatches.HasValue;
        if(breakdown) {
            AddDistribution(block.Children,"",new [] {
                new SettingShare {name="모델",tokens=r.modelMatches.Value,pct=100.0*r.modelMatches.Value/r.compared},
                new SettingShare {name="추론",tokens=r.effortMatches.Value,pct=100.0*r.effortMatches.Value/r.compared}
            },r.compared);
        }
        if(r.performance!=null) {
            StackPanel section=block;
            foreach(string line in r.performance) {
                if(breakdown && line.StartsWith("모델 ") && line.Contains("%") && line.Contains(" · 추론 "))continue;
                bool heading=line=="버전별 추천 일치율" || line=="개인화 보정 효과" ||
                    line=="최근 완료 요청" || line=="작업별 추천 일치율" || line=="작업별 반복 불일치";
                if(heading) {
                    section=new StackPanel();
                    var panel=new Border{Child=section,Padding=new Thickness(12,9,12,10),
                        Margin=new Thickness(0,5,0,5),CornerRadius=new CornerRadius(12)};
                    panel.SetResourceReference(Border.BackgroundProperty,"Card");
                    rows.Add(panel);
                }
                section.Children.Add(InsightLine(line,heading));
            }
        }
        rows.Add(InsightLine("추론 토큰 절약 시나리오",true));
        if(r.eligibleTurns.HasValue) {
            rows.Add(InsightLine("계산 대상 "+Num(r.eligibleTurns.Value)+"건 · 후보 중 제외 "+Num(r.excludedTurns??0)+"건"));
            if((r.excludedTurns??0)>0)rows.Add(InsightLine("설정이 섞이거나 토큰 기록이 불완전한 요청은 제외했습니다."));
            if(r.eligiblePct.HasValue && r.eligible>0)
                rows.Add(InsightLine("전체 처리 토큰 중 대상 추론 토큰 비중 "+r.eligiblePct.Value.ToString("0.00")+"%"));
        }
        if(r.scenario==null)rows.Add(InsightLine("같은 모델에서 추천보다 높은 추론 수준으로 사용한 추론 토큰이 확인되지 않았습니다."));
        else {
            rows.Add(InsightLine("같은 모델에서 추천보다 높게 추론한 요청의 추론 토큰 "+Num(r.eligible)+"개 기준"));
            rows.Add(InsightLine("10% 감소 시 "+Num(r.scenario[0])+"개   ·   25% 감소 시 "+Num(r.scenario[1])+"개",true));
            rows.Add(InsightLine("가정에 따른 계산입니다. 실제 절감량과 요금은 확인할 수 없습니다."));
        }
        if(r.missing>0)rows.Add(InsightLine("추론 토큰 미확인 기록 "+Num(r.missing)+"건 제외"));
    }
    void DrawInsights(UsageAnalysis analysis,bool supported,RoutingStats routing) {
        var rows=Get<StackPanel>("InsightRows").Children;
        rows.Clear();
        if(!supported)insightTab=0;
        Get<UniformGrid>("InsightTabs").Visibility=supported?Visibility.Visible:Visibility.Collapsed;
        for(int i=0;i<insightTabs.Length;i++) {
            var button=Get<Button>(insightTabs[i]);
            button.SetResourceReference(Control.ForegroundProperty,i==insightTab?"Accent":"Muted");
            if(i==insightTab)button.SetResourceReference(Control.BackgroundProperty,"Badge");
            else button.Background=Brushes.Transparent;
        }
        Get<StackPanel>("ChartArea").Visibility=Get<Border>("UsagePanel").Visibility=
            insightTab==0?Visibility.Visible:Visibility.Collapsed;
        if(insightTab==0 || insightTab==4)return;
        if(insightTab==3){DrawRouting(rows,routing);return;}
        if(analysis==null)rows.Add(InsightLine("이 기간에 확인된 기록이 없습니다."));
        else if(insightTab==1) {
            rows.Add(InsightLine("기간 비교  ·  계산",true));
            rows.Add(InsightLine("이전  "+analysis.baseline+"  →  선택 기간"));
            foreach(string value in analysis.comparison)rows.Add(InsightLine(value));
            rows.Add(InsightLine("처리량 상위 채팅  ·  실측 합계",true));
            rows.Add(InsightLine("채팅을 누르면 비중과 변화율을 확인할 수 있습니다."));
            foreach(var chat in analysis.ranking)AddRank(rows,chat);
        } else {
            rows.Add(InsightLine("최적화 제안  ·  추정",true));
            foreach(string tip in analysis.tips) {
                var box=new Border {CornerRadius=new CornerRadius(10),Padding=new Thickness(10,6,10,6),
                    Margin=new Thickness(0,4,0,4),Child=InsightLine(tip)};
                box.SetResourceReference(Border.BackgroundProperty,"Card");
                rows.Add(box);
            }
            rows.Add(InsightLine("작업 종류에 따라 달라집니다. 절감량은 확인할 수 없습니다."));
        }
        var divider=new Border {Height=1,Margin=new Thickness(0,9,0,8)};
        divider.SetResourceReference(Border.BackgroundProperty,"Line");
        rows.Add(divider);
    }
    void AddRank(UIElementCollection rows,ChatShare chat) {
        var line=new DockPanel();
        var value=new TextBlock {Text=Num(chat.tokens),FontSize=13,Margin=new Thickness(6,0,0,0)};
        DockPanel.SetDock(value,Dock.Right);line.Children.Add(value);
        string label=String.IsNullOrWhiteSpace(chat.title)?"채팅":chat.title;
        line.Children.Add(new TextBlock {Text=chat.code+"  "+label,TextTrimming=TextTrimming.CharacterEllipsis});
        var toggle=new Button {Content=line,ToolTip=label,HorizontalContentAlignment=HorizontalAlignment.Stretch,
            Padding=new Thickness(4,7,4,7)};
        WireHover(toggle);
        var detail=InsightLine("실측  압축 "+chat.compactions+"회"+(chat.archived?"  ·  보관됨":"")+
            "\n계산  비중 "+chat.share.ToString("0.0")+"%  ·  이전 대비 "+chat.trend+
            "\n캐시 "+(chat.cachePct.HasValue?chat.cachePct.Value.ToString("0.0")+"%":"—")+
            "  ·  기록당 "+Num(chat.average)+" 토큰"+
            (chat.handoff?"\n추정  작업 인수인계 검토":"\n추정  인수인계 추천 없음"));
        detail.Visibility=Visibility.Collapsed;
        toggle.Click+=delegate {detail.Visibility=detail.IsVisible?Visibility.Collapsed:Visibility.Visible;};
        rows.Add(toggle);rows.Add(detail);
    }
    void DrawBars(TokenTotals slice,DateTime first) {
        var bars=Get<UniformGrid>("StatsBars");
        bars.Children.Clear();
        var series=slice.bars;
        bars.Columns=series.Length;
        long peak=0;
        foreach(long n in series)peak=Math.Max(peak,n);
        bool hourly=statsPeriod==0;
        Func<int,string> tick=i=>hourly?i.ToString("00")+"시":first.AddDays(i).ToString("MM-dd");
        Get<TextBlock>("StatsLeft").Text=tick(0);
        Get<TextBlock>("StatsMid").Text=series.Length<3?"":tick(series.Length/2);
        Get<TextBlock>("StatsRight").Text=series.Length==1?"":tick(series.Length-1);
        Get<TextBlock>("StatsEmpty").Visibility=peak==0?Visibility.Visible:Visibility.Collapsed;
        for(int i=0;i<series.Length;i++){
            long n=series[i];
            bool future=hourly && i>Int32.Parse(statistics.checkedAt.Substring(0,2));
            var column=new Grid {Height=100,Background=Brushes.Transparent,ToolTip=tick(i)+"  ·  "+(future?"집계 전":Num(n)+" 토큰")};
            var bar=new Border {CornerRadius=new CornerRadius(4,4,0,0),MaxWidth=42,
                Margin=new Thickness(series.Length>7?1:4,0,series.Length>7?1:4,0),VerticalAlignment=VerticalAlignment.Bottom,
                Height=n==0?0:Math.Max(2,78.0*n/peak),Background=n==peak?Gradient("#17BBA1","#18A995"):Gradient("#428BE9","#459BDA"),Opacity=n==peak?1:.78};
            column.Children.Add(bar);
            if(n>0 && n==peak && series.Length<=7) {
                string high=n>=100000000?(n/100000000.0).ToString("0.#")+"억":
                    n>=10000?(n/10000.0).ToString(n>=1000000?"0":"0.#")+"만":Num(n);
                var mark=new TextBlock {Text=high,FontSize=12,
                    HorizontalAlignment=HorizontalAlignment.Center,TextTrimming=TextTrimming.CharacterEllipsis};
                mark.SetResourceReference(TextBlock.ForegroundProperty,"Accent");
                column.Children.Add(mark);
            }
            bars.Children.Add(column);
        }
    }
    void AddShare(TokenTotals project,long total) {
        double share=total==0?0:(double)project.values[0].Value/total;
        var stack=new StackPanel();
        var row=new DockPanel();
        var number=new TextBlock {Text=Num(project.values[0])+"   "+(100*share).ToString("0.0")+"%",FontSize=13,Margin=new Thickness(8,0,0,0)};
        DockPanel.SetDock(number,Dock.Right);
        row.Children.Add(number);
        row.Children.Add(new TextBlock {Text=project.label,TextTrimming=TextTrimming.CharacterEllipsis});
        stack.Children.Add(row);
        var track=new Border {Height=4,CornerRadius=new CornerRadius(2),Margin=new Thickness(0,5,0,0)};
        track.SetResourceReference(Border.BackgroundProperty,"Track");
        var fill=new Border {CornerRadius=new CornerRadius(2),HorizontalAlignment=HorizontalAlignment.Left,Background=Gradient("#3989F3","#12BCA6")};
        track.SizeChanged+=delegate {fill.Width=track.ActualWidth*share;};
        track.Child=fill;
        stack.Children.Add(track);
        var button=new Button {Content=stack,ToolTip=project.label,Padding=new Thickness(5,6,5,6),HorizontalContentAlignment=HorizontalAlignment.Stretch};
        if(statsFocus==project)button.SetResourceReference(Control.BackgroundProperty,"Card");
        WireHover(button);
        button.Click+=delegate {statsFocus=project;DrawStats();};
        Get<StackPanel>("StatsList").Children.Add(button);
    }
 }
}
