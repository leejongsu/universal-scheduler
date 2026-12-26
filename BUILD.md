# Windows 설치판(`UniversalScheduler-Setup-1.1.0.exe`) 빌드 안내

이 저장소는 **GitHub Actions (`windows-latest`)** 에서 테스트 → PyInstaller(exe) → Inno Setup 6(Setup.exe) → GitHub Release 게시까지 자동으로 합니다.

## 자동 빌드 (권장)

- `main` 브랜치에 push 하거나, Actions 탭에서 **Build Windows installer** → *Run workflow* 를 누릅니다.
- 워크플로 파일: `.github/workflows/build-windows.yml`
- 하는 일
  1. `python test_scheduler.py` — 단위 테스트(95개)가 모두 통과해야 다음으로 넘어갑니다.
  2. `pyinstaller --noconfirm --clean --onedir --windowed --name UniversalScheduler --icon installer\app.ico universal_scheduler.py`
     → `dist\UniversalScheduler\UniversalScheduler.exe` (+ `_internal\`, 파이썬 내장)
  3. 고정 실행 확인: exe 를 실제로 띄워 `projects.json` 이 **exe 옆 폴더**에 생기는지 봅니다(frozen 경로 확인). 테스트로 생긴 설정 파일은 지우고 패키징합니다.
  4. Inno Setup 6 으로 `installer\setup.iss` 컴파일 → `output\UniversalScheduler-Setup-1.1.0.exe`
  5. 산출물을 Actions artifact 로 올리고, GitHub Release `v1.1.0` 에 첨부합니다. (다운로드 링크는 Releases 페이지에서)

## 직접 빌드 (Windows PC 에서)

```powershell
python -m pip install pyinstaller
python test_scheduler.py
pyinstaller --noconfirm --clean --onedir --windowed --name UniversalScheduler --icon installer\app.ico universal_scheduler.py
& "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\setup.iss
# → output\UniversalScheduler-Setup-1.1.0.exe
```

## 빌드가 왜 이렇게 되어 있나

- **onedir + Inno Setup**: `--onefile` 은 실행할 때마다 임시 풀기 때문에 시작이 느리고 백신 오탐이 잦습니다. `--onedir` 결과를 Inno Setup 이 통째로 설치하는 방식이 시작이 빠르고 안정적입니다.
- **frozen 경로**: PyInstaller exe 에서는 `sys.frozen` 이 참입니다. `universal_scheduler.py` 의 `app_base_dir()` 가 이때 `Path(sys.executable).parent`(설치 폴더)를 씁니다. `_MEIPASS`(임시 풀기 폴더)를 쓰지 않으므로 `projects.json` · `scheduler_history.json` · `logs\` · `.universal_scheduler.lock` 이 설치 폴더에 남아 재시작·업그레이드 후에도 유지됩니다.
- **자동 실행**: frozen 일 때는 `UniversalScheduler.exe` 를 인자 없이 시작프로그램 바로가기(또는 `.bat`)에 등록합니다. 소스 실행 때는 예전처럼 `pythonw.exe "universal_scheduler.py"`.
- **`.py` 단계**: frozen exe 는 파이썬 인터프리터가 아니므로 `build_command()` 가 `python`/`python3`/`py` 를 PATH 에서 찾아 실행합니다. 없으면 안내 문구와 함께 그 단계를 실패 처리합니다. `.bat`/`.exe`/`.ps1` 단계는 파이썬 없이 그대로 동작합니다.
- **설치 스크립트**: `installer/setup.iss` — `PrivilegesRequired=lowest`, `%LOCALAPPDATA%\Programs\UniversalScheduler`, 한국어 마법사(`compiler:Languages\Korean.isl`), 시작 메뉴·바탕화면 바로가기, 설치 후 실행(선택). `projects.json` 등 사용자 데이터는 설치 파일에 넣지 않습니다.
