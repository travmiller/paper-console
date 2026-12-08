title: The Dark Cave
author: PC-1
blurb: Explore a cave, find a lost treasure, and get out alive.
order: 20

== start
You stand at the mouth of a dark cave. A cool breeze carries the scent of earth and
something else... adventure? The morning sun warms your back, but shadows beckon from
within.
* Light your torch and enter -> cave_entrance
* Search the ground outside -> search_outside
* Call out into the darkness -> call_out

== cave_entrance
Your torch flickers to life, casting dancing shadows on ancient stone walls. The passage
splits ahead - one path slopes downward into darkness, the other winds upward. You hear
dripping water from the lower path.
* Take the downward path -> underground_river
* Climb the upper path -> crystal_chamber
* Examine the cave walls -> wall_paintings

== search_outside
Among the rocks and weeds, you find a rusty key half-buried in the dirt. It looks old,
perhaps centuries old. There's an inscription but it's too worn to read.
@set has_key
* Pocket the key and enter -> cave_entrance
* Leave the key, enter cave -> cave_entrance
* Examine the key closer -> examine_key

== examine_key
The key is made of bronze, green with age. The inscription seems to read '...treasure of
the...' but the rest is illegible. It feels significant somehow.
* Keep it and enter cave -> cave_entrance

== call_out
"HELLO?" Your voice echoes deep into the cave. For a moment, silence. Then... something
stirs in the darkness. Heavy footsteps approach. You see two glowing eyes!
* Stand your ground -> face_guardian
* Run inside past it! -> run_past
* Flee back to safety -> flee_ending

== face_guardian
A massive stone golem emerges, but stops when it sees you. "A visitor after all these
years," it rumbles. "Seek you the treasure? Only the worthy may pass."
* "I am worthy!" -> golem_test
* "What treasure?" -> golem_lore
* Attack the golem! -> bad_ending_golem

== golem_lore
"Long ago, a great wizard hid his grimoire here. Many have tried to claim it. All have
failed. The crystal chamber holds the answer, but only for those who truly see."
@set knows_secret
* "I am worthy!" -> golem_test
* Thank it and proceed -> cave_entrance

== golem_test
"Answer this: What has roots nobody sees, is taller than trees, up up it goes, yet never
grows?"
* "A mountain!" -> golem_correct
* "A tower!" -> golem_wrong
* "I don't know." -> golem_wrong

== golem_correct
The golem nods slowly. "You may pass, and I grant you this blessing." A warm light
envelops you. You feel stronger, wiser. The golem steps aside, revealing a hidden passage.
@set golem_blessing
* Take the hidden passage -> treasure_room
* Enter the main cave -> cave_entrance

== golem_wrong
"Incorrect." The golem's eyes dim. "You may still enter, but the easy path is not for
you." It moves aside, blocking a hidden passage you briefly glimpsed.
* Enter the main cave -> cave_entrance

== run_past
You sprint into the darkness! The creature swipes at you but misses. You tumble down a
slope and land in an underground river. Cold water rushes around you.
* Swim with the current -> river_ride
* Grab a rock, climb out -> underground_river

== underground_river
The river flows through a vast cavern, lit by glowing mushrooms. Fish dart beneath
crystal-clear water. On a small island in the middle, you see a chest!
* Wade to the island -> chest_approach
* Follow river downstream -> river_ride
* Eat some mushrooms -> mushroom_vision

== chest_approach
The chest is ornate but locked. There's a keyhole shaped like... a bronze key? The chest
is cold to the touch.
* ?has_key Try the rusty key -> chest_open
* ?!has_key Force it open -> chest_trap
* Leave it alone -> underground_river

== chest_open
The key fits perfectly! Inside you find a glowing amulet and a map. The map shows a
treasure room behind the crystal chamber. The amulet pulses with warmth.
@set has_amulet has_map
* Head to crystal chamber -> crystal_chamber

== chest_trap
As you pry at the lock, a needle jabs your finger! Poison! Your vision blurs... When you
wake, the chest is gone. Was it ever real? You feel weakened.
@set poisoned
* Continue exploring -> underground_river

== mushroom_vision
The mushroom tastes earthy. Colors swirl. You see visions of an ancient wizard hiding a
book, speaking words of power. "Only through crystal truth shall the path be revealed."
The vision fades.
@set had_vision
* Seek the crystals -> crystal_chamber
* Rest by the river -> underground_river

== river_ride
The current carries you through twisting tunnels. Light appears ahead! You emerge at a
beautiful waterfall inside the mountain. Behind the falls, you spot a cave entrance.
* Enter the hidden cave -> treasure_room
* Climb up the waterfall -> crystal_chamber

== crystal_chamber
Massive crystals fill this chamber, refracting your torchlight into rainbows. In the
center, a pedestal holds a strange mirror. Your reflection looks... different somehow.
* Look in the mirror -> mirror_look
* Touch a crystal -> crystal_touch
* ?has_map Search for hidden doors -> find_secret

== mirror_look
The mirror shows not your face, but a door behind you that isn't really there. Or is it?
When you turn, a faint outline shimmers in the crystal wall.
@set saw_door
* Reach for the wall -> find_secret
* Examine the pedestal -> pedestal_secret

== crystal_touch
The crystal hums at your touch. Energy flows through you! You feel a connection to the
cave itself, sensing its passages and secrets. A hidden room lies behind the east wall.
@set crystal_bonded
* Find the hidden room -> treasure_room
* Take a crystal shard -> take_shard

== take_shard
You break off a small crystal. It glows softly in your hand - a permanent light source.
The cave seems to sigh, but doesn't object.
@set has_shard
* Find the hidden room -> treasure_room

== pedestal_secret
The pedestal has a small drawer! Inside: a note reading "The worthy see beyond
reflections" and a tiny silver key.
@set has_silver_key
* Go through shimmer wall -> treasure_room

== find_secret
Your hand passes through what seemed solid stone! It's an illusion. Beyond lies a passage
lined with gold-flecked marble.
* Enter the passage -> treasure_room

== wall_paintings
Ancient paintings cover the walls! They tell of a wizard who sought to preserve forbidden
knowledge. The final panel shows the treasure room... guarded by a riddle lock.
@set knows_riddle
* Continue into cave -> cave_entrance

== treasure_room
You've found it! A vast chamber filled with gold coins, jewels, and ancient artifacts. In
the center, on a stone lectern, rests a leather-bound grimoire radiating power.
* Take the grimoire -> grimoire_take
* Fill pockets with gold -> gold_ending
* Read the grimoire here -> read_grimoire

== grimoire_take
As your hands close on the grimoire, knowledge floods your mind! Ancient spells, forgotten
lore, secrets of the universe. You've claimed the wizard's legacy.
@ending victory

== gold_ending
You fill your pockets and bags with treasure. Rich beyond imagination! As you turn to
leave, you notice the grimoire has vanished. Wealth is yours, but wisdom remains hidden.
@ending partial

== read_grimoire
The first page reads: "Knowledge shared is knowledge multiplied." As you read aloud, the
treasure transforms into copies of the book. They scatter magically across the world,
enlightening all humanity. You've transcended mere treasure.
@ending perfect

== bad_ending_golem
Your weapon shatters against living stone. The golem's fist crashes down. In the darkness,
you wonder if the treasure was ever real...
@ending death

== flee_ending
You run from the cave, never looking back. Years later, you wonder what might have been.
The cave's secrets remain hidden, waiting for a braver soul.
@ending neutral
