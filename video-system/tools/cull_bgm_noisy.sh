#!/bin/sh
# Chuyen 25 bai BGM on ao sang _unlisted/ (chay tren VPS).
# Dung:  sh cull_bgm_noisy.sh [/opt/video-system/assets/music/bgm]
BGM="${1:-/opt/video-system/assets/music/bgm}"
cd "$BGM" || exit 1
mkdir -p _unlisted

[ -f "celebratory__aurea_carmina.mp3" ] && mv -n "celebratory__aurea_carmina.mp3" _unlisted/ && echo "moved celebratory__aurea_carmina.mp3"
[ -f "celebratory__blue_ska.mp3" ] && mv -n "celebratory__blue_ska.mp3" _unlisted/ && echo "moved celebratory__blue_ska.mp3"
[ -f "celebratory__disco_con_tutti.mp3" ] && mv -n "celebratory__disco_con_tutti.mp3" _unlisted/ && echo "moved celebratory__disco_con_tutti.mp3"
[ -f "celebratory__feelin_good.mp3" ] && mv -n "celebratory__feelin_good.mp3" _unlisted/ && echo "moved celebratory__feelin_good.mp3"
[ -f "celebratory__lagoa_v2.mp3" ] && mv -n "celebratory__lagoa_v2.mp3" _unlisted/ && echo "moved celebratory__lagoa_v2.mp3"
[ -f "celebratory__pookatori_and_friends.mp3" ] && mv -n "celebratory__pookatori_and_friends.mp3" _unlisted/ && echo "moved celebratory__pookatori_and_friends.mp3"
[ -f "energetic__club_diver.mp3" ] && mv -n "energetic__club_diver.mp3" _unlisted/ && echo "moved energetic__club_diver.mp3"
[ -f "energetic__cortosis.mp3" ] && mv -n "energetic__cortosis.mp3" _unlisted/ && echo "moved energetic__cortosis.mp3"
[ -f "energetic__cut_and_run.mp3" ] && mv -n "energetic__cut_and_run.mp3" _unlisted/ && echo "moved energetic__cut_and_run.mp3"
[ -f "energetic__latin_industries.mp3" ] && mv -n "energetic__latin_industries.mp3" _unlisted/ && echo "moved energetic__latin_industries.mp3"
[ -f "energetic__movement_proposition.mp3" ] && mv -n "energetic__movement_proposition.mp3" _unlisted/ && echo "moved energetic__movement_proposition.mp3"
[ -f "energetic__robo_western.mp3" ] && mv -n "energetic__robo_western.mp3" _unlisted/ && echo "moved energetic__robo_western.mp3"
[ -f "mysterious__secret_of_tiki_island.mp3" ] && mv -n "mysterious__secret_of_tiki_island.mp3" _unlisted/ && echo "moved mysterious__secret_of_tiki_island.mp3"
[ -f "quirky__adventures_in_adventureland.mp3" ] && mv -n "quirky__adventures_in_adventureland.mp3" _unlisted/ && echo "moved quirky__adventures_in_adventureland.mp3"
[ -f "quirky__batty_mcfaddin.mp3" ] && mv -n "quirky__batty_mcfaddin.mp3" _unlisted/ && echo "moved quirky__batty_mcfaddin.mp3"
[ -f "quirky__call_to_adventure.mp3" ] && mv -n "quirky__call_to_adventure.mp3" _unlisted/ && echo "moved quirky__call_to_adventure.mp3"
[ -f "quirky__goblin_tinker_soldier_spy.mp3" ] && mv -n "quirky__goblin_tinker_soldier_spy.mp3" _unlisted/ && echo "moved quirky__goblin_tinker_soldier_spy.mp3"
[ -f "quirky__radio_martini.mp3" ] && mv -n "quirky__radio_martini.mp3" _unlisted/ && echo "moved quirky__radio_martini.mp3"
[ -f "quirky__run_amok.mp3" ] && mv -n "quirky__run_amok.mp3" _unlisted/ && echo "moved quirky__run_amok.mp3"
[ -f "triumphant__beachfront_celebration.mp3" ] && mv -n "triumphant__beachfront_celebration.mp3" _unlisted/ && echo "moved triumphant__beachfront_celebration.mp3"
[ -f "triumphant__comin_round_the_mountain.mp3" ] && mv -n "triumphant__comin_round_the_mountain.mp3" _unlisted/ && echo "moved triumphant__comin_round_the_mountain.mp3"
[ -f "triumphant__funky_chunk.mp3" ] && mv -n "triumphant__funky_chunk.mp3" _unlisted/ && echo "moved triumphant__funky_chunk.mp3"
[ -f "triumphant__new_friendly.mp3" ] && mv -n "triumphant__new_friendly.mp3" _unlisted/ && echo "moved triumphant__new_friendly.mp3"
[ -f "triumphant__newer_wave.mp3" ] && mv -n "triumphant__newer_wave.mp3" _unlisted/ && echo "moved triumphant__newer_wave.mp3"
[ -f "triumphant__pinball_spring.mp3" ] && mv -n "triumphant__pinball_spring.mp3" _unlisted/ && echo "moved triumphant__pinball_spring.mp3"
echo "done. active=$(ls *.mp3 2>/dev/null | wc -l) unlisted=$(ls _unlisted/*.mp3 2>/dev/null | wc -l)"
