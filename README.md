# ascii-bot

아스키 아트 인스타(@ascii.k.dev) 릴스 승인 봇.

- PC에서 `approve_bot.py send` 가 새 릴스를 텔레그램으로 보내고 `posts/이름.json` 기록을 남긴다.
- 이 저장소의 GitHub Actions(`승인 확인`)가 5분마다 텔레그램 버튼을 확인해서, 승인된 릴스를 인스타에 올리고 링크를 보낸다.
- 토큰은 저장소 Secrets 에만 있다. 이 저장소에는 비밀값을 절대 커밋하지 않는다.
- 원본 코드: `F:\ascii-art-insta\tools\approve_bot.py` (고친 뒤 여기로 복사)
