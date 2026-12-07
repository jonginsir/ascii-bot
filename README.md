# ascii-bot

아스키 아트 인스타(@ascii.k.dev) 릴스 승인 봇.

- PC에서 `approve_bot.py send` 가 새 릴스를 텔레그램으로 보내고 `posts/이름.json` 기록을 남긴다.
- 이 저장소의 GitHub Actions(`승인 확인`)가 5분마다 텔레그램 버튼을 확인해서, 승인된 릴스를 인스타에 올리고 링크를 보낸다.
- `하루 기록`(매일 21시)이 팔로워·좋아요·댓글을 `stats.csv` 에 쌓고 텔레그램으로 한 줄 보고한다.
- 댓글 선물: 새 댓글 → 텔레그램 [나무 만들기] → 받기 DM → PC가 이름 나무 렌더(`gifts/<id>.render.json`) → [보내기] → 영상 DM. 기록은 `gifts/`.
- 토큰은 저장소 Secrets 에만 있다. 이 저장소에는 비밀값을 절대 커밋하지 않는다.
- 원본 코드: `F:\ascii-art-insta\tools\approve_bot.py` (고친 뒤 여기로 복사)
