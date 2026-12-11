# 컨텍스트 알림

Codex에서 긴 대화를 이어갈 때, **압축이 가까워지면 한 번**, **압축이 끝나면 한 번** 한국어로 알려주는 플러그인입니다. 사용량 확인과 알림 판단은 각자의 PC에서 이루어집니다.

[처음 설치하기](#처음-설치하기) · [새 버전으로 업데이트](#새-버전으로-업데이트) · [자주 묻는 질문](#자주-묻는-질문)

## 채팅에서는 이렇게 보여요

| 언제 | 알림 예시 |
| --- | --- |
| 예상 압축 기준의 **90%**에 도달했을 때 | 대화가 압축 기준에 가까워졌습니다. 최근 사용량 약 360,000토큰 · 예상 기준 400,000토큰. |
| 자동 또는 수동 압축이 **실제로 끝났을 때** | 이전 대화의 컨텍스트 압축이 완료됐습니다. |

40만 토큰은 예시입니다. 실제 기준은 모델과 설정에 따라 달라집니다. 압축 직후 사용량이 여전히 높아도 사전 알림은 반복되지 않습니다. **사용량이 경고선 아래로 내려갔다가 다시 올라올 때** 다음 사전 알림이 한 번 뜹니다.

## 처음 설치하기

### 1. 터미널에서 플러그인 설치

Windows에서는 **PowerShell**, macOS와 Linux에서는 **터미널**을 여세요. `codex --version`으로 버전이 표시되면 아래 두 줄을 차례로 실행하세요. 첫 줄은 GitHub 저장소를 플러그인 목록에 등록하고, 둘째 줄은 컨텍스트 알림을 내 PC에 설치합니다.

```sh
codex plugin marketplace add https://github.com/G-LePiz/context-notifier.git --ref main
codex plugin add context-notifier@context-notifier-local
```

### 2. Codex에서 훅 5개 신뢰

훅은 메시지 전송이나 압축 완료 같은 시점에 플러그인을 실행하는 장치입니다. **Codex 데스크톱 → 설정 → Hooks**를 여세요. 채팅 입력창에 **Review hooks**가 보이면 거기서 열어도 됩니다.

| 확인할 훅 | 컨텍스트 알림에서 하는 일 |
| --- | --- |
| `UserPromptSubmit` · `PreToolUse` · `Stop` | 메시지를 보낼 때, 도구를 쓰기 전, 응답이 끝날 때 최근 사용량을 확인합니다. |
| `PreCompact` | 첫 사전 알림을 보내기 전에 자동 압축이 시작되면 그 시점에 알려줍니다. |
| `PostCompact` | 압축이 끝났다는 알림을 표시합니다. |

**컨텍스트 알림** 소속인지 확인하고 각 훅의 실행 내용을 검토한 뒤 **신뢰**를 선택하세요. Codex CLI를 사용한다면 채팅 입력창에 `/hooks`를 입력해 같은 항목을 검토할 수 있습니다. [Codex 훅 안내](https://learn.chatgpt.com/docs/hooks)

### 3. 새 채팅에서 사용

새 Codex 채팅을 열고 평소처럼 대화하세요. 짧은 대화에서 알림이 없는 것은 정상입니다. 위 조건이 충족되면 Codex가 채팅에 훅 메시지를 표시합니다.

## 새 버전으로 업데이트

**팀에서 새 버전 안내를 받으면**, GitHub에서 설치한 각 팀원이 자기 PC의 터미널에서 아래 두 줄을 차례로 실행하세요.

```sh
codex plugin marketplace upgrade context-notifier-local
codex plugin add context-notifier@context-notifier-local
```

1. 첫 줄이 GitHub `main`의 최신 플러그인 목록을 가져옵니다. **둘째 줄까지 실행해야** 최신 배포본이 내 PC에 설치됩니다.
2. Codex **설정 → Hooks**를 여세요. 훅 코드가 바뀐 경우, 다시 신뢰하라는 항목의 변경 내용을 검토하고 **신뢰**를 선택하세요.
3. **새 채팅**을 열어 업데이트한 버전을 사용하세요.

## 자주 묻는 질문

<details>
<summary><strong>설치했는데 훅이나 알림이 보이지 않아요.</strong></summary>

먼저 Codex 데스크톱을 재시작하고 **설정 → Hooks**에서 컨텍스트 알림의 훅 5개를 신뢰했는지 확인하세요. 그런 다음 새 채팅을 여세요. 알림은 사용량이 경고선에 도달하거나 실제 압축이 완료될 때 표시되며, 표시 위치는 Codex 클라이언트에 따라 달라질 수 있습니다.

훅 실행에는 Python 3.11 이상이 필요합니다. Windows에서는 기본 위치의 Codex 데스크톱 번들 Python을 먼저 사용하고, 찾을 수 없으면 PATH의 `python`을 사용합니다. macOS와 Linux에서는 PATH의 `python3`를 사용합니다.

</details>

<details>
<summary><strong>압축 기준은 어떻게 계산하고, 내 PC에 무엇을 저장하나요?</strong></summary>

현재 채팅 기록의 마지막 512 KiB에서 최근 요청의 토큰 수와 보고된 컨텍스트 크기를 읽습니다. 로컬 모델 정보와 사용자·프로젝트의 기본 TOML 설정을 함께 사용해 압축 기준을 추정합니다. 프로필, 관리 정책, 실행 시점의 설정이나 백그라운드 압축에 따라 실제 압축 시점은 달라질 수 있습니다.

대화와 설정은 읽기 전용으로 사용합니다. 중복 알림을 방지하기 위해 플러그인 전용 로컬 SQLite에 채팅 식별자, 경고 상태, 마지막 압축 완료 시점의 기록 위치를 보관합니다. 압축 후 새 사용량을 확인할 수 없으면 사전 알림은 대기합니다.

</details>

<details>
<summary><strong>ZIP이나 로컬 폴더에서 설치할 수도 있나요?</strong></summary>

ZIP을 받았다면 먼저 압축을 풀고 이 README가 있는 폴더에서 터미널을 열어 아래 명령을 실행하세요. 이후 위의 설치 절차와 같이 훅 5개를 신뢰하고 새 채팅을 여세요. 위 업데이트 명령은 GitHub 저장소를 등록해서 설치한 경우에 사용합니다.

```sh
codex plugin marketplace add .
codex plugin add context-notifier@context-notifier-local
```

</details>

<details>
<summary><strong>개발용 테스트는 어떻게 실행하나요?</strong></summary>

Python 3.11 이상에서 저장소 루트의 터미널을 열고 실행하세요.

```sh
python tests/test_notifications.py -v
```

임시 채팅 기록으로 경계값, 두 번의 압축 주기, 여러 훅의 동시 호출, 채팅별 상태 분리, 토큰 정보가 없는 경우와 Windows 훅 실행 명령을 검증합니다.

</details>
