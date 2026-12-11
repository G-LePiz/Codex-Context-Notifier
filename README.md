# 컨텍스트 알림

Codex에서 평소처럼 대화하면 예상 자동 압축 기준의 **90%**에 도달했을 때 한국어로 한 번 알립니다. 예를 들어 기준이 40만 토큰이면 최근 사용량이 약 36만 토큰에 도달한 시점부터 알릴 수 있습니다. 실제 압축이 끝나면 완료 메시지를 표시하고 다음 압축 주기의 알림을 준비합니다.

## GitHub에서 설치

Codex CLI가 설치된 터미널에서 다음 두 줄을 실행합니다.

```sh
codex plugin marketplace add https://github.com/G-LePiz/context-notifier.git --ref main
codex plugin add context-notifier@context-notifier-local
```

Codex 데스크톱의 **설정 → Hooks** 또는 입력창의 **Review hooks**에서 컨텍스트 알림의 훅 5개를 검토하고 신뢰를 선택합니다. 이후 새 채팅에서 평소처럼 대화하면 됩니다. CLI에서는 `/hooks`로 검토할 수 있습니다. [Codex 훅 안내](https://learn.chatgpt.com/docs/hooks)

## 업데이트

GitHub에서 설치한 사용자는 다음 명령으로 `main` 브랜치의 최신 배포본을 가져와 설치할 수 있습니다.

```sh
codex plugin marketplace upgrade context-notifier-local
codex plugin add context-notifier@context-notifier-local
```

훅이 변경된 버전은 **설정 → Hooks**에서 변경 내용을 다시 검토하고 신뢰한 뒤 새 채팅을 엽니다.

## ZIP 또는 로컬 폴더에서 설치

이 README가 있는 폴더에서 실행합니다.

```powershell
codex plugin marketplace add .
codex plugin add context-notifier@context-notifier-local
```

설치 후 위와 같은 방법으로 훅을 신뢰합니다. 플러그인이 목록에 아직 표시되지 않으면 앱을 재시작합니다.

## 실행 환경

Windows에서는 설치된 Codex 데스크톱의 기본 위치에서 번들 Python을 찾고, 그 위치에 없으면 PATH의 `python`을 사용합니다. macOS와 Linux에서는 PATH의 `python3`를 사용합니다. Python 3.11 이상이 필요합니다.

## 알림 시점

- 사용자 메시지 제출, 도구 실행 전, 응답 종료 시에 해당 채팅의 최신 사용량을 확인합니다. 이미 안내한 주기에는 추가 경고를 생략합니다.
- 최근 요청의 토큰 수, 보고된 컨텍스트 크기, 로컬 모델 정보, 사용자 및 프로젝트의 기본 TOML 설정을 바탕으로 기준을 추정합니다. 프로필·관리 정책·실행 시점의 설정이나 백그라운드 압축에 따라 실제 압축 시점은 달라질 수 있습니다.
- 첫 압축 전에 사용량을 확인하기 어려우면 자동 압축 시작 시 한 번 알립니다. 압축이 끝난 뒤에는 사용량이 경고선 아래로 내려갔다가 다시 경고선에 도달할 때 한 번 알립니다. 사용량이 계속 높거나 측정값이 없으면 사전 알림은 대기합니다.
- 자동 또는 수동 압축이 완료되면 Codex의 완료 이벤트에 맞춰 메시지를 표시합니다. 알림은 Codex의 훅 메시지로 전달되며 표시 위치는 클라이언트에 따릅니다.

훅은 Codex가 지정한 현재 채팅 기록의 마지막 512 KiB 내에서 사용량 레코드를 찾습니다. 플러그인 전용 로컬 데이터 폴더에는 SQLite로 채팅 식별자, 경고 여부, 마지막 압축 완료 시 파일 위치만 저장합니다. 대화와 설정은 읽기 전용으로 사용합니다.

## 검증

Python 3.11 이상에서 `python tests/test_notifications.py -v`를 실행합니다. 임시 채팅 기록으로 경계값과 두 번의 압축 주기, 여러 훅의 동시 호출, 채팅별 상태 분리, 토큰 정보가 없는 경우, Windows 훅 실행 명령을 검증합니다.
