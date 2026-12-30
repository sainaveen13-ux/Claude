"""Writes queue.json (order, captions, public links). Usage: python make_queue.py <commit with the video files>"""
import json, sys
RAW = "https://raw.githubusercontent.com/sainaveen13-ux/Claude/%s/physics-chain/instagram/"
TAGS = {"d": "#physics #dominoes #chainreaction #satisfying", "m": "#math #science #doubling #satisfying"}
ITEMS = [  # key, words that must be in the YouTube title, tag set, caption (dominoes never follow each other)
 ("paper", "30 times", "m", "Fold a paper 30 times and it reaches space.\n\nEvery fold doubles it. 10 folds is as tall as a mug. 23 folds beats the tallest building in the world.\n\nHow many folds can you really do?\n\n3D animation of the maths."),
 ("car", "car", "d", "Can a 1 cm domino crush a car?\n\nEvery domino is 1.5 times taller than the last. The final one is 6.6 metres.\n\nNext is a house. Will it fall?\n\n3D animation."),
 ("bounce", "bounce", "m", "Every bounce goes twice as high, all the way to space.\n\nThe first one is 2 cm. Number 20 passes Everest.\n\nHow many until it passes the Moon?\n\n3D animation of a thought experiment. A real ball loses height."),
 ("house", "house", "d", "A 1 cm domino flattens a house.\n\nEach domino is 1.5 times taller than the one before. Number 21 is as tall as a ten-storey building.\n\nThe next one is solid gold. Falls or too heavy?\n\n3D animation."),
 ("penny", "cent", "m", "$1 million today, or 1 cent doubled every day for 30 days?\n\nAfter two weeks the cent is only about $82. On day 30 it is $5,368,709.\n\nWhich one did you pick?\n\n3D animation of the maths."),
 ("things", "sim card", "d", "A SIM card knocks over a 10-storey building.\n\nTwenty-one things, one touch. Each is 1.5 times taller than the one before.\n\nWhat would you put in the middle?\n\n3D animation."),
 ("rice", "rice", "m", "1 grain of rice, doubled 64 times, becomes a mountain.\n\nThe last square of the chessboard alone gets over 9 quintillion grains.\n\nAt which square would you have noticed the trap?\n\n3D animation of the maths."),
 ("gold", "gold", "d", "A 1 cm wooden domino topples a giant gold one.\n\nThe first weighs less than a gram. The last, 33 metres of solid gold, would weigh about 35,000 tonnes.\n\nNext: 852 metres. How many dominoes will it take?\n\n3D animation."),
 ("paper_moon", "42 times", "m", "Fold a paper 42 times and it reaches the Moon.\n\n27 folds passes Everest. 30 is in space. 42 is about 440,000 km.\n\nYou pick what we double next: 1 ant, 1 step or 1 second?\n\n3D animation of the maths."),
 ("852m", "852", "d", "A 1 cm domino topples an 852 metre one.\n\nIt takes only 29 dominoes to go from a fingernail to something taller than the tallest building in the world.\n\nNext: Mount Everest. How many more will it take?\n\n3D animation."),
 ("water", "drop of water", "m", "1 drop of water, doubled 50 times, swallows a stadium.\n\n15 doublings fill a big bottle. 50 make about 56 billion litres.\n\nWhat should it swallow next: a mountain, a city or the Moon?\n\n3D animation of the maths."),
 ("everest", "everest", "d", "A 1 cm domino topples one taller than Everest.\n\nEach is 1.5 times taller than the one before. Number 35 is 9.7 kilometres tall.\n\nNext: the edge of space. Will it reach?\n\n3D animation."),
]
if __name__ == "__main__":
    b = RAW % sys.argv[1]
    q = [{"key": k, "title_has": t, "video_url": f"{b}{k}.mp4", "cover_url": f"{b}{k}.jpg", "caption": f"{c}\n{TAGS[g]}"} for k, t, g, c in ITEMS]
    json.dump(q, open("queue.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)
