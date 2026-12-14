using System.Windows;
using System.Windows.Controls;

namespace ContextNotifier {
 public sealed class NotificationRule {
    public bool warning,completion,multi,smart,showCaution,showEarly,showUrgent;
    public int percent,caution,early,urgent;
    public NotificationRule Copy(){return (NotificationRule)MemberwiseClone();}
 }
 public partial class Tray {
    int ruleIndex;
    readonly string[] ruleTabs={"GlobalRule","ProjectRule","ChatRule"};

    void InitRules() {
        for(int i=0;i<ruleTabs.Length;i++) {
            int index=i;
            Click(ruleTabs[i],()=>{
                if(setting==null || setting.profiles==null)return;
                if(!StoreRule()){Notice("먼저 현재 알림 비율과 단계 순서를 확인하세요.");return;}
                Notice(""); ruleIndex=index; ShowRule();
            });
        }
        Click("OverrideRule",()=>{
            if(setting==null || ruleIndex==0)return;
            var rules=setting.profiles;
            rules[ruleIndex]=rules[ruleIndex]==null?EffectiveRule().Copy():null;
            ShowRule();
        });
        Click("Multi",()=>{
            if(setting==null || setting.profiles==null)return;
            if(!StoreRule()){Notice("알림 비율과 단계 순서를 확인하세요.");return;}
            var rule=setting.profiles[ruleIndex];
            rule.multi=!rule.multi; Notice(""); ShowRule();
        });
        foreach(var name in new[]{"ShowCaution","ShowEarly","ShowUrgent","Smart"})
            Click(name,()=>Toggle(name,!On(name)));
    }
    NotificationRule EffectiveRule() {
        var rules=setting.profiles;
        for(int i=ruleIndex;i>0;i--)if(rules[i]!=null)return rules[i];
        return rules[0];
    }
    void LoadRules() {
        ruleIndex=0;
        bool supported=setting.profiles!=null;
        foreach(var name in new[]{"Scopes","MultiRow","SmartRow","SmartInfo"})
            Get<FrameworkElement>(name).Visibility=supported?Visibility.Visible:Visibility.Collapsed;
        Get<StackPanel>("RuleFields").IsEnabled=true;
        Get<StackPanel>("Stages").Visibility=Visibility.Collapsed;
        Get<StackPanel>("SinglePercent").Visibility=Visibility.Visible;
        if(supported)ShowRule();
    }
    void ShowRule() {
        var rules=setting.profiles;
        var r=EffectiveRule();
        bool own=rules[ruleIndex]!=null;
        for(int i=0;i<3;i++) {
            var tab=Get<Button>(ruleTabs[i]);
            tab.IsEnabled=i<rules.Length;
            tab.SetResourceReference(Control.ForegroundProperty,i==ruleIndex?"Accent":"Muted");
        }
        var target=Get<TextBlock>("RuleTarget");
        target.Text=ruleIndex==0?"모든 채팅의 기본값":ruleIndex==1?"프로젝트  ·  "+setting.project:
            "채팅  ·  "+(current==null?"":current.title);
        target.ToolTip=target.Text;
        var toggle=Get<Button>("OverrideRule");
        toggle.Visibility=ruleIndex==0?Visibility.Collapsed:Visibility.Visible;
        toggle.Content=own?"개별 설정 중  ·  상위 설정으로 복원":"상위 설정 사용 중  ·  개별 설정하기";
        Get<StackPanel>("RuleFields").IsEnabled=own;
        Toggle("Warn",r.warning); Toggle("Done",r.completion);
        Toggle("Multi",r.multi); Toggle("Smart",r.smart);
        Toggle("ShowCaution",r.showCaution); Toggle("ShowEarly",r.showEarly); Toggle("ShowUrgent",r.showUrgent);
        Get<StackPanel>("Stages").Visibility=r.multi?Visibility.Visible:Visibility.Collapsed;
        Get<StackPanel>("SinglePercent").Visibility=r.multi?Visibility.Collapsed:Visibility.Visible;
        Get<TextBox>("WarnAt").Text=r.percent.ToString();
        Get<TextBox>("Caution").Text=r.caution.ToString();
        Get<TextBox>("Early").Text=r.early.ToString();
        Get<TextBox>("Urgent").Text=r.urgent.ToString();
    }
    bool StoreRule() {
        var r=setting.profiles[ruleIndex];
        if(r==null)return true;
        int percent,caution,early,urgent;
        if(!int.TryParse(Get<TextBox>("WarnAt").Text,out percent) || percent<50 || percent>99 ||
           !int.TryParse(Get<TextBox>("Caution").Text,out caution) || caution<1 ||
           !int.TryParse(Get<TextBox>("Early").Text,out early) || early<=caution ||
           !int.TryParse(Get<TextBox>("Urgent").Text,out urgent) || urgent<=early || urgent>99)return false;
        r.percent=percent; r.caution=caution; r.early=early; r.urgent=urgent;
        r.warning=On("Warn"); r.completion=On("Done"); r.smart=On("Smart");
        r.showCaution=On("ShowCaution"); r.showEarly=On("ShowEarly"); r.showUrgent=On("ShowUrgent");
        return true;
    }
 }
}
