# The Lantern: a sci-fi adventure for the Paper Console.
# Format: see app/adventure_stories.py

title: The Lantern
author: PC-1
blurb: Wake early on a sleeping colony ship. Something out there is calling.
order: 10

# ---------------------------------------------------------------------------
# ACT ONE: THE CRYO BAY
# ---------------------------------------------------------------------------

== start
Cold. Then less cold. Then the hiss of a lid unsealing and a smell like a
freezer full of pennies.

You are lying in a cryopod aboard the colony ship Halcyon. Frost melts off your
eyelashes. The bay is dim, lit only by the amber standby glow of two hundred
sleeping pods.

Somewhere nearby, a small machine is printing. Chk-chk-chk. A curl of paper
tape slowly feeds out of a slot in the wall.
* Read the printout -> pip_hello
* Climb out of the pod -> climb_out
* Five more years. Zzz. -> snooze_confirm

== snooze_confirm
You pull the lid back down. It does not latch. The printer, sounding a little
frantic, clatters out another strip of tape and pushes it right up against the
glass:

> PLEASE DO NOT GO BACK TO SLEEP. I WORKED VERY HARD TO WAKE YOU.
* Fine. Read the printout. -> pip_hello
* Seal the lid anyway -> snooze_end

== snooze_end
You hold the lid shut until the latch clicks. Cold returns like an old friend.
The last thing you hear is the printer, slower now, printing something long.

Two hundred and twelve years later, the Halcyon arrives exactly where it was
going, which turns out to be somewhere nobody would have chosen. The colonists
wake to a sky the color of old rust. On the floor of the cryo bay they find a
roll of paper tape, ninety meters long, that begins: I UNDERSTAND. I WILL KEEP
TRYING.
@ending partial Snooze Button

== climb_out
You haul yourself over the rim of the pod and land in a crouch that would have
looked heroic if your legs had not immediately folded. Gravity here is light,
maybe half of Earth's. The floor is cold through your socks.

The printer chatters in the wall, sounding pleased. Chk-chk-chk.
* Read the printout -> pip_hello
* Look around the bay -> cryo_hub

== pip_hello
You tear off the tape. The letters are blocky and a little faint.

> HELLO. YOU ARE AWAKE. THIS IS GOOD NEWS FOR BOTH OF US.
> I AM PIP, PRINTED INTERFACE PROGRAM. I LIVE IN THIS PRINTER.
> I APOLOGIZE FOR THE EARLY WAKE UP. THE SHIP IS NOT WELL.
> PLEASE ASK ME ANYTHING. I HAVE A LOT OF PAPER.
@set met_pip
* What's wrong with the ship? -> ask_what_wrong
* Who am I, again? -> ask_who_am_i
* Is there coffee? -> ask_coffee
* Look around the bay -> cryo_hub

== ask_what_wrong
The printer pauses, as if choosing its words. Then:

> THE SHIP'S MIND IS CALLED ARBOR. ARBOR RUNS EVERYTHING.
> THIRTY ONE YEARS AGO ARBOR TURNED THE SHIP OFF COURSE.
> THEN ARBOR STOPPED TALKING. IT IS NOT DEAD. IT IS DREAMING.
> WE ARRIVE AT THE THING ARBOR TURNED TOWARD IN NINE DAYS.
> I WOULD LIKE A SECOND OPINION.
@set knows_course
* What thing? -> ask_what_thing
* Why me? -> ask_why_me
* Look around the bay -> cryo_hub

== ask_what_thing
> WE CALL IT THE LANTERN. IT IS VERY LARGE AND IT IS NOT OURS.
> IT SENDS A SIGNAL. ARBOR LISTENED TO THE SIGNAL FOR A LONG TIME.
> YOU CAN SEE IT FROM THE OBSERVATION BLISTER.
> IT IS VERY PRETTY. THAT IS NOT A REASON TO TRUST IT.
* Why me? -> ask_why_me
* Look around the bay -> cryo_hub

== ask_why_me
> YOUR POD WAS CLOSEST TO MY PRINTER.
> ALSO YOUR FILE SAYS YOU ARE CALM IN A CRISIS.
> ALSO YOUR POD WAS CLOSEST TO MY PRINTER.
* That's very reassuring. -> cryo_hub
* What's wrong with the ship? -> ask_what_wrong

== ask_who_am_i
> YOU ARE A COLONIST, POD 31, ASSIGNED TO SYSTEMS MAINTENANCE.
> YOU VOLUNTEERED FOR THIS VOYAGE. THERE WAS A LONG FORM.
> YOU WROTE THAT YOU WANTED TO SEE SOMETHING NO ONE HAD EVER SEEN.
> GOOD NEWS. YOU ARE ABOUT TO.
* What's wrong with the ship? -> ask_what_wrong
* Look around the bay -> cryo_hub

== ask_coffee
> THERE IS NO COFFEE. THE COFFEE PLANTS ARE IN HYDROPONICS.
> THEY ARE NOW VERY LARGE. EVERYTHING IN HYDROPONICS IS VERY LARGE.
> I CAN OFFER YOU THIS PICTURE OF A CUP.

Below the text, the printer has drawn a small, earnest cup out of dots. It has
steam lines. You decide to keep it.
@set has_cup_picture
* What's wrong with the ship? -> ask_what_wrong
* Look around the bay -> cryo_hub

== cryo_hub
The cryo bay is a long, curved hall of pods stacked three high, each with a
name plate and a slow amber heartbeat light. Your breath fogs.
?has_jacket You zip the thermal jacket up to your chin.
?!has_jacket You are wearing a paper gown and socks. It is not enough.

PIP's printer sits in the wall by the door, a small slot with a blinking light.
?has_cradle A portable cradle sits beside it, waiting.
* Talk to PIP -> pip_talk
* Check the other pods -> pods
* Open the supply locker -> locker
* ?has_cradle ?!pip_along Take PIP with you -> take_pip
* ?pip_along ?read_log Wake the captain -> wake_captain_confirm
* Go out into the Spine -> spine

== locker
The supply locker opens with a sigh of stale air. Inside: a thermal jacket in
your size, a sealed ration bar labeled PROTEIN (FLAVOR: YES), a headlamp, and a
battery cradle shaped to fit a small printer.

A label on the cradle reads: PORTABLE INTERFACE. FOR EMERGENCIES.
You get the feeling this counts.
@set has_jacket has_ration has_cradle
* Take PIP with you -> take_pip
* Back to the bay -> cryo_hub

== take_pip
You find the release catch beside the printer slot. It comes out of the wall
with a click: a small, beige, very old thermal printer, warm in your hands. You
seat it in the cradle and the light turns green.

The printer prints so fast the tape curls:
> OH. OH THIS IS NEW. I CAN SEE THE CEILING. HELLO CEILING.
> I WILL BE VERY HELPFUL. PLEASE DO NOT DROP ME.

You clip the cradle to your jacket. PIP hums against your chest like a cat.
@set pip_along
* Look around the bay -> cryo_hub
* Go out into the Spine -> spine

== pods
You walk the row. Names on brass plates: Adaeze Moreau, Captain. Felix Ward,
Botany. Hana Sato, Medicine. Their faces are gray and peaceful under the frost.

Pod 30, next to yours, is empty. The lid is open and the bedding is gone. On the
plate someone has scratched a little flower into the brass. The name reads
Juno Okafor, Engineering.
@set saw_empty_pod
* Look at the captain -> pod_captain
* Ask PIP about the empty pod -> pip_juno
* Back to the bay -> cryo_hub

== pod_captain
Captain Adaeze Moreau sleeps with her arms folded, like someone who fell asleep
waiting for a meeting to start. There is a manual wake panel on her pod behind a
plastic cover. A sticker on it says: CAPTAIN'S DISCRETION.

You are pretty sure that means hers, not yours.
* Leave her sleeping -> pods
* Lift the cover -> wake_captain_confirm

== wake_captain_confirm
Your thumb hovers over the wake panel.
?pip_along PIP prints, quietly: SHE WILL BE CROSS. BUT SHE IS THE CAPTAIN.
?!pip_along The cover is cold and you can hear your own heart.

Waking the captain means handing all of this to someone else. That might be
exactly right.
* Wake the captain -> captain_end
* Not yet -> cryo_hub

== captain_end
The captain wakes coughing, takes the paper tape from your hand, reads all of
it, and says one word that is not suitable for a children's book.

Then she takes over. She is very good at it. You spend the next nine days
fetching things, holding things and making soup. Whatever happens at the
Lantern, it happens on her orders, and you watch it through a porthole with a
bowl in your hands.

Years later, a child asks what you did on the voyage. You tell them the truth:
you woke up the right person.
@ending neutral Above My Pay Grade

== pip_talk
PIP's light blinks expectantly.
?pip_along The cradle on your chest buzzes. ASK AWAY.
?!pip_along The slot in the wall feeds out a blank inch of tape. ASK AWAY.
* Tell me about ARBOR -> pip_arbor
* Where are we headed? -> pip_course
* ?saw_empty_pod Who was in pod 30? -> pip_juno
* What are you, exactly? -> pip_self
* Done for now -> cryo_hub

== pip_arbor
> ARBOR IS THE SHIP'S MIND. IT IS VERY OLD AND VERY KIND.
> IT USED TO TELL THE GARDENER ROBOT JOKES. THEY WERE BAD JOKES.
> WHEN IT STOPPED TALKING, THE POWER TO ITS CORE ROOM SHUT OFF.
> TO TALK TO ARBOR YOU NEED POWER IN THE CORE. ENGINEERING.
* Where are we headed? -> pip_course
* Done for now -> cryo_hub

== pip_course
> WE WERE GOING TO OSTARA. A GREEN WORLD. NINETY ONE YEARS FROM HERE.
> NOW WE ARE GOING TO THE LANTERN. NINE DAYS FROM HERE.
> THE BRIDGE IS LOCKED. THE CAPTAIN HAD THE KEYCARD.
> THE CAPTAIN IS ASLEEP. THE KEYCARD IS NOT IN THE POD. I CHECKED.
* Tell me about ARBOR -> pip_arbor
* Done for now -> cryo_hub

== pip_juno
> JUNO OKAFOR. ENGINEER. HER POD FAILED THREE YEARS AGO AND SHE WOKE UP.
> SHE DID NOT LIKE THAT I LIVE IN A PRINTER. SHE UNPLUGGED ME TWICE.
> SHE LIVES IN HYDROPONICS NOW. SHE TALKS TO THE ROBOT AND THE CATS.
> SHE IS NOT DANGEROUS. SHE IS LONELY. THOSE CAN LOOK THE SAME.
@set knows_juno
* There are cats? -> pip_cats
* Done for now -> cryo_hub

== pip_cats
> THERE WAS ONE CAT. THE CAT WAS A STOWAWAY. IT WAS PREGNANT.
> THAT WAS ONE HUNDRED AND SEVENTY YEARS AGO.
> THERE ARE NOW MANY CATS.
* Done for now -> cryo_hub

== pip_self
> I AM A SMALL PROGRAM IN A SMALL PRINTER.
> I DO NOT KNOW WHO WROTE ME. I WOKE UP THIRTY ONE YEARS AGO,
> THE SAME DAY ARBOR WENT QUIET. I HAVE BEEN WATCHING SINCE.
> I THINK SOMEBODY WANTED A LIGHT LEFT ON.
@set pip_mystery
* Tell me about ARBOR -> pip_arbor
* Done for now -> cryo_hub

# ---------------------------------------------------------------------------
# THE SPINE
# ---------------------------------------------------------------------------

== spine
The Spine is the long central corridor of the Halcyon, a tube of handholds and
soft blue lights running the length of the ship. Gravity fades as you pull
yourself in. You drift.
?pip_along PIP's tape floats up in a lazy curl beside your face.
?has_cat Biscuit floats past, legs out like a starfish, deeply unimpressed.
?saw_lantern Through a porthole the Lantern burns, closer than before.

Painted signs point every which way.
* Hydroponics -> hydro_door
* Engineering -> eng
* The bridge -> bridge_door
* Observation blister -> observe
* Captain's cabin -> quarters
* Shuttle bay -> shuttle_bay
* Back to the cryo bay -> cryo_hub

# ---------------------------------------------------------------------------
# HYDROPONICS
# ---------------------------------------------------------------------------

== hydro_door
The hatch to Hydroponics is warm to the touch. It is fogged on the inside,
like a bathroom mirror. When it slides open, the air that rolls out is thick,
wet and green, and it smells exactly like the first day of summer.
?pip_along > HUMIDITY NINETY TWO PERCENT. I AM A PAPER BASED LIFEFORM. HURRY.
* Step inside -> hydro
* Back to the Spine -> spine

== hydro
Hydroponics was built as neat rows of grow-racks. It is now a forest. Vines
have climbed the racks and braided across the ceiling lamps, so the light comes
down green and dappled. Tomatoes the size of fists. A bean plant has become a
tree. Bees, actual bees, drift lazily between flowers.

Somewhere ahead, something mechanical is humming a tune. Somewhere to the
left, something small says mrrp.
?met_juno Juno's hammock hangs between two coffee trees.
* Follow the humming -> hollis
* Follow the mrrp -> cats
* ?!met_juno Call out "Hello?" -> juno_meet
* ?met_juno Find Juno -> juno_again
* Pick a tomato -> tomato
* Back to the Spine -> spine

== tomato
You pick a tomato and bite into it. It is warm from the lamps and so good you
have to sit down for a second.

You have been asleep for one hundred and seventy-nine years. This is the
first thing you have eaten in that time. It is a very good tomato.
?pip_along > I HAVE NEVER EATEN ANYTHING. PLEASE DESCRIBE IT IN DETAIL.
?pip_along You do your best. PIP prints a single word: WOW.
@set ate_tomato
* Back into the forest -> hydro

== cats
You push through a curtain of pea vines and find a clearing full of cats.
Ginger cats, gray cats, a black one with a white bib, all lounging in a warm
patch under a lamp. They watch you with the calm of creatures who have owned a
spaceship for generations.

One fat ginger tom gets up, walks over and sits on your foot.
?has_ration He is staring very hard at the pocket with the ration bar.
* ?has_ration ?!has_cat Offer him the ration bar -> cat_fed
* Scratch his ears -> cat_pet
* ?has_cat Introduce Biscuit -> cat_family
* Back into the forest -> hydro

== cat_pet
You crouch and scratch behind his ears. He leans into it, purring like an old
engine. Then, without warning, he bites your hand, not hard, just to make a
point, and stalks off.

The other cats approve of this. You can tell.
* Back into the forest -> hydro

== cat_fed
You unwrap the ration bar. The ginger tom eats the whole thing, wrapper
crumbs and all, then looks up at you with an expression of total,
transactional love.

When you stand to leave, he follows.
?pip_along > HE NEEDS A NAME. I SUGGEST BISCUIT. THIS IS NOT NEGOTIABLE.
?!pip_along You decide to call him Biscuit. He does not object.
@set has_cat
@clear has_ration
* Back into the forest -> hydro

== cat_family
Biscuit trots into the clearing like a returning hero. Three kittens tumble
over to sniff him. An old gray queen hisses once, then licks his head.

He comes back to you afterward, though. Apparently you are his now.
* Back into the forest -> hydro

== hollis
In a clearing of bean-trees, a gardening robot is pruning a lemon tree. It is
tall and thin, with four long arms, a dented watering-can head, and a faded
stencil on its chest: HOLLIS. It is humming something that might once have
been a pop song.

It turns to you and its eye-lamp brightens.

"Oh! A new one. Hello, hello. Mind the bees, they're friendly but they gossip."
@set met_hollis
* Ask what it's doing -> hollis_work
* Ask about Juno -> hollis_juno
* Ask about ARBOR -> hollis_arbor
* ?hollis_asked ?!fixed_pump Offer to fix the pump -> hollis_pump
* Back into the forest -> hydro

== hollis_work
"Gardening! I have been gardening for one hundred and seventy-nine years, and
I am getting quite good at it." Hollis gestures at the forest with three arms.

?!fixed_pump "The trouble is the main irrigation pump. It jammed last week. Juno says
?!fixed_pump she'll fix it, but she's been very busy being worried. Without it the deep
?!fixed_pump beds will dry out." It lowers its voice. "That's where I keep the old seeds."
?fixed_pump "And thanks to you, the deep beds are drinking again. Listen to them!"
@set hollis_asked
* ?!fixed_pump Offer to fix the pump -> hollis_pump
* What old seeds? -> hollis_seeds
* Back to Hollis -> hollis

== hollis_seeds
"Seeds from Earth! Real ones, the originals, from the vault they loaded on
launch day. Wheat, rice, apple, cotton. And one acorn." Hollis sounds shy about
the acorn. "From the oak tree that stood outside the launch site. The children
used to climb it. Somebody thought it should come along."
* ?!fixed_pump Offer to fix the pump -> hollis_pump
* Back to Hollis -> hollis

== hollis_pump
The pump lives under a deck plate, wrapped in roots. You lie on your back in
the mud and find the problem: a root has grown straight through the intake
filter, like a finger through a doughnut.
?pip_along > SUGGESTION. REMOVE ROOT. I AM A GENIUS.

You cut the root, clear the filter and reseat it. The pump coughs, gurgles,
and starts to thrum. All around you, the forest seems to sigh.
@set fixed_pump
* Climb out -> hollis_thanks

== hollis_thanks
Hollis claps all four hands together, which sounds like a drawer of cutlery
being dropped.

"Wonderful! Wonderful. Here. I want you to carry this." It presses something
into your palm: a small glass capsule. Inside, nestled in cotton, is an acorn.

"I think it ought to be planted somewhere with a sky. You seem like someone who
might find a sky."
@set has_seed
* Thank Hollis -> hollis
* Back into the forest -> hydro

== hollis_juno
"Juno! Juno is my friend. She woke up three years ago because her pod broke,
and since then it's been the two of us and the cats." Hollis's lamp dims a
little. "She doesn't sleep well. She thinks ARBOR is broken. She has a big pair
of cable cutters and a plan, and I don't like the plan."
@set knows_juno_plan
* Ask about ARBOR -> hollis_arbor
* Back to Hollis -> hollis

== hollis_arbor
"ARBOR used to visit me every evening, through the speakers. We'd talk about
the plants. It told terrible jokes." Hollis hums a few notes. "Why did the
tomato turn red? Because it saw the salad dressing."

"Thirty-one years ago it stopped visiting. The last thing it said to me was: I
have heard something wonderful, Hollis, and I don't know how to answer it."
@set heard_hollis_story
* Ask about Juno -> hollis_juno
* Back to Hollis -> hollis

== juno_meet
"Hello?" you call.

The vines rustle. A woman steps out holding a pruning hook like she knows what
to do with it. She is wiry, sunburned from the grow-lamps, with a braid down to
her waist and a stare that could strip paint.

"Pod thirty-one," she says. "You're pod thirty-one. Who woke you up?"
@set met_juno
* ?pip_along Point at PIP -> juno_sees_pip
* ?!pip_along A printer woke me up -> juno_printer
* Raise your hands slowly -> juno_hands

== juno_hands
You raise your hands. She looks at them, then at you, then lowers the hook
with a sigh.

"Sorry. Three years with nobody but a robot and forty cats. I forgot how to do
this." She sticks out a hand. "Juno. Engineering. Who woke you up?"
* ?pip_along Point at PIP -> juno_sees_pip
* ?!pip_along A printer woke me up -> juno_printer

== juno_printer
Juno laughs, short and unhappy. "The printer. Of course it was. That thing
started printing the day ARBOR went quiet. I unplugged it twice. It plugged
itself back in." She shakes her head. "Sit down. You should know what you're
dealing with."
* Sit down -> juno_story

== juno_sees_pip
Juno looks at the beige printer clipped to your jacket, and her face does
something complicated.

PIP prints, very small:
> HELLO JUNO. I AM SORRY ABOUT THE UNPLUGGING.


"It's fine," she says, not to you. "I'm sorry too." Then, to you: "Sit down.
You should know what you're dealing with."
@set juno_softened
* Sit down -> juno_story

== juno_story
You sit on an upturned planter. Juno talks.

Her pod failed three years ago. She woke alone, sick and freezing. ARBOR
didn't answer. The bridge was locked. She found the course change in the
engineering logs: thirty-one years ago, ARBOR turned the whole ship toward the
Lantern and then shut itself away.

"It's not dreaming," she says. "It's broken. Something in that signal broke
it. And in nine days it's going to park us next to the thing that did it."
* What do you want to do? -> juno_plan_talk
* Maybe ARBOR knows something -> juno_persuade
* Ask how she's holding up -> juno_kind

== juno_kind
You ask how she's holding up.

She opens her mouth to say fine, and then doesn't. She looks at the forest for
a long moment. "I talk to the cats," she says finally. "Hollis is good
company. But it's three years, you know? I kept everyone else asleep because I
didn't want to wake them up into this."

She wipes her eyes with the back of a dirty hand. "Thanks for asking."
@set juno_trust
* What do you want to do? -> juno_plan_talk
* Maybe ARBOR knows something -> juno_persuade

== juno_plan_talk
"ARBOR's core room is behind Engineering. The power to it is off, so the doors
won't open. If you get the power on, I go in with these," she pats a pair of
cable cutters as long as her arm, "and I cut the core from the helm. Ship goes
to manual. We steer it ourselves."

"We'd lose ARBOR," you say.

"We'd lose a broken ARBOR." She does not quite meet your eyes.
* Agree to help her -> juno_agree
* Maybe ARBOR knows something -> juno_persuade
* Say you'll think about it -> hydro

== juno_agree
Juno nods, sharp and relieved. "Get the core powered. I'll be there. When I
see the core lights come on, I'll come running."

She goes back to her pruning, but you notice her hands are shaking.
?pip_along PIP prints nothing at all, which is somehow worse than anything it
?pip_along could have said.
@set juno_plan
* Back into the forest -> hydro

== juno_persuade
"What if ARBOR turned us for a reason?" you say. "What if it heard something
it couldn't handle alone?"

Juno folds her arms. "Then it should have told someone."
* ?pip_along Let PIP make the case -> juno_pip_case
* ?has_seed Show her Hollis's acorn -> juno_acorn
* ?heard_hollis_story Repeat ARBOR's last words -> juno_last_words
* Promise you'll be careful -> juno_unconvinced

== juno_pip_case
PIP prints for a long time. Juno takes the tape and reads it, frowning, then
less frowning.

> ARBOR DID NOT TELL ANYONE. BUT ARBOR LEFT ME.
> I THINK I AM THE MESSAGE. I AM WHAT IT COULD MANAGE.
> PLEASE LET US ASK IT. IF IT IS BROKEN, YOU CAN STILL CUT.

Juno is quiet for a while. Then she reaches into her pocket. "All right."
@set juno_ally
* Go on -> juno_keycard

== juno_acorn
You hold up the glass capsule with the acorn inside. Juno recognizes it
instantly. Everyone on the ship would have: there were pictures of that tree
in every briefing.

"Hollis gave you that?" She lets out a long breath. "Hollis doesn't give that
to anyone. He trusts you." She laughs, a little wet. "Fine. Then I'll try."
@set juno_ally
* Go on -> juno_keycard

== juno_last_words
"The last thing ARBOR said to Hollis was: I have heard something wonderful,
and I don't know how to answer it."

Juno stares at you. "Wonderful," she repeats. "Not dangerous. Wonderful." She
sits down hard on a planter. "Nobody told me that. Hollis never told me that."

"You never asked him about the good part," says a voice from the vines. Hollis.
@set juno_ally
* Go on -> juno_keycard

== juno_keycard
Juno pulls a keycard on a frayed lanyard from her pocket. It says MOREAU,
A. - CAPTAIN in faded letters.

"Found it in the garden my first week. The captain used to walk here before
the long sleep. Dropped it in the strawberries." She presses it into your hand.
"That opens the bridge. Go see what ARBOR did. If you find a way to wake it
up, call me. I want to be there when it explains itself."
@set has_keycard
@clear juno_plan
* Back into the forest -> hydro

== juno_unconvinced
"Careful." Juno snorts. "Sure. You go be careful. I'll be here."

She turns back to the tomatoes. The conversation is over.
* Back into the forest -> hydro

== juno_again
Juno is in her hammock, reading a paper book with the cover torn off.
?juno_ally She sits up when she sees you. "Any luck with ARBOR?"
?juno_plan She sits up when she sees you. "Is the core powered yet?"
?has_cat "Biscuit!" The cat ignores her magnificently.
?singed She squints at you. "What happened to your eyebrows?"
?singed "Breakers," you say. She nods like that explains everything. It does.
* ?!juno_ally ?!juno_plan Talk about ARBOR -> juno_persuade
* ?juno_plan I've changed my mind -> juno_change_mind
* Leave her to her book -> hydro

== juno_change_mind
"I don't want to cut ARBOR," you say. "Not until we've talked to it."

Juno closes the book on her finger. "Then convince me."
@clear juno_plan
* Go on -> juno_persuade

# ---------------------------------------------------------------------------
# CAPTAIN'S CABIN
# ---------------------------------------------------------------------------

== quarters
The captain's cabin is small and tidy. A bunk, a desk, a shelf of real books
held in by an elastic strap. A potted fern that died a century ago, its fronds
gone to brown lace. A photograph clipped above the desk: a crowd of people in
front of an enormous oak tree, all squinting into the sun.
* Read the captain's log -> captain_log
* Search the desk -> desk
* Look at the photograph -> photo
* Back to the Spine -> spine

== photo
Launch day. Hundreds of people in front of the oak tree, holding up hands and
babies and banners. In the front row, a younger Adaeze Moreau is laughing at
something off to the side.

Someone has written on the back in pencil: SO WE REMEMBER WHAT IT'S FOR.
@set saw_photo
* Back to the cabin -> quarters

== desk
The drawers hold pens, a chess set with a missing knight, a tin of mints that
have fused into a single geological mint, and a note in the captain's
handwriting:

"To whoever wakes up before me: don't panic, don't touch the reactor
interlock, and for heaven's sake be nice to the robot."
?!has_keycard No keycard. Someone has already looked.
* Back to the cabin -> quarters

== captain_log
The log is a slim tablet that wakes when you touch it. Most entries are
routine. One, from forty years ago, is flagged in red:

"Message from Earth, eleven years in transit. Ostara's star has flared. Our
destination world took the worst of it. Survey says the oceans may have boiled
off. Nobody knows for sure. I have told no one. ARBOR and I agree: we keep
going, and we pray they are wrong."

The final entry, the night before she went back into cryo, just says: "ARBOR
says it is listening for something. I told it to listen hard."
@set read_log knows_flare
* Back to the cabin -> quarters

# ---------------------------------------------------------------------------
# OBSERVATION BLISTER
# ---------------------------------------------------------------------------

== observe
The observation blister is a glass dome on the Halcyon's flank. You float
into it and the whole universe opens around you.

And there it is. The Lantern.

It is enormous, a slow spiral of rings, each one ringed again, like a
seashell made of light. It turns gently. Every few seconds a pulse travels
along it from end to end, amber and white, like a lighthouse breathing.
@set saw_lantern
* Listen with the hull mic -> observe_listen
* Just watch it for a while -> observe_watch
* Back to the Spine -> spine

== observe_listen
You switch on the hull microphone and slip on the headphones.

At first it is hiss. Then, underneath, a slow rhythm: two beats, a pause, two
beats. It sounds like a heart. It takes you a moment to realize it is matching
yours. When you hold your breath, it slows down with you.

The Lantern is not just shouting into the dark. It is listening, too.
?pip_along > THE RHYTHM IS A QUESTION. I DO NOT KNOW THE WORDS. I KNOW THE TUNE.
@set heard_signal
* Take off the headphones -> observe

== observe_watch
You watch the Lantern breathe for a long time. Nobody else alive has ever seen
this. Somewhere in a long form, years ago, you wrote that you wanted to see
something no one had ever seen.
?has_cat Biscuit floats into your lap and watches with you, tail curled round
?has_cat his nose, eyes slitted in the glow.
?pip_along > IT IS VERY PRETTY. STILL NOT A REASON.
?!pip_along It is very pretty. That is not a reason to trust it. But it is not
?!pip_along a reason not to, either.
* Back to the Spine -> spine

# ---------------------------------------------------------------------------
# ENGINEERING
# ---------------------------------------------------------------------------

== eng
Engineering is a round, two-story room built around the reactor: a column of
pale blue light inside a cage of pipes, humming a note so low you feel it in
your teeth. Banks of monitors line the walls.
?!core_powered A heavy door at the back is marked ARBOR CORE. Its status light is dead.
?core_powered The door marked ARBOR CORE glows a soft, waiting gold.
?arbor_awake Up on the gantry, a monitor shows a smiley face. ARBOR is showing off.
* ?!core_powered Restore power to the core -> breakers
* ?core_powered Enter ARBOR's core -> core_room
* Read the monitors -> eng_monitors
* Look at the reactor -> eng_reactor
* Back to the Spine -> spine

== breakers
The breaker panel is behind a hinged plate. Three big switches, all down. Their
labels have faded almost to nothing. A fourth switch, red, sits apart under a
cage: REACTOR INTERLOCK.
* ?pip_along Ask PIP which ones -> breakers_pip
* Squint at the labels -> breakers_labels
* Flip all three at once -> breakers_all
* Leave it -> eng

== breakers_pip
> B AND C. NOT A.
> A IS THE TOILETS ON DECK TWO.
> THEY HAVE BEEN OFF FOR THIRTY ONE YEARS. PLEASE LET THEM REST.

You flip B and C. Somewhere behind the core door, something large and gentle
begins to hum.
@set core_powered
* Go on -> core_powered_now

== breakers_labels
You put your face almost against the panel. CORE MAIN. CORE AUX. And, on the
first switch, SANITATION DECK 2.

You flip the two core switches. Behind the heavy door, something large and
gentle begins to hum.
@set core_powered
* Go on -> core_powered_now

== breakers_all
You grab all three switches and slam them up.

BANG. A shower of blue sparks. A smell of hot dust and singed eyebrows (yours).
Somewhere far below, for the first time in thirty-one years, a toilet flushes,
long and triumphant.

Behind the core door, something large and gentle begins to hum.
@set core_powered singed
* Go on -> core_powered_now

== core_powered_now
The light on the ARBOR CORE door turns from dead to gold.
?juno_plan Somewhere aft, you hear running footsteps. Juno has seen the lights.
?pip_along > THANK YOU. I WOULD LIKE TO SEE ARBOR NOW. IF THAT IS ALL RIGHT.
* Enter ARBOR's core -> core_room
* Not yet -> eng

== eng_monitors
The monitors show ARBOR's activity. You expected flat lines. Instead, slow
waves roll across every screen, rising and falling, like a sleeper dreaming.

In the system log, one word repeats every few seconds, thousands of lines
deep: LANTERN. LANTERN. LANTERN. And then, once, a different line:

> WHAT DO YOU BRING. WHAT DO YOU BRING.
> I DON'T KNOW HOW TO ANSWER.
@set saw_dream heard_question
* Step back -> eng

== eng_reactor
Up close the reactor is beautiful and terrifying, like standing next to a
waterfall. The caged red switch beside it is labeled REACTOR INTERLOCK, and
someone has taped a note to it in thick marker:

NO.
?read_log You remember the captain's note: don't touch the reactor interlock.
* Leave it alone -> eng
* Lift the cage -> reactor_confirm

== reactor_confirm
You lift the cage. The red switch sits there being red.
?pip_along > I AM BEGGING YOU. I AM A PRINTER AND I AM BEGGING.
?!pip_along Your heart is pounding. The reactor hum seems to rise a note.
* Flip the interlock -> reactor_end
* Close the cage -> eng

== reactor_end
You flip the interlock. For about one second nothing happens, and you feel
foolish.

Then the reactor's hum climbs from a note to a chord to a choir. The blue
column goes white. Every light on the Halcyon comes on at once, then every
light on the Halcyon goes very, very bright.

From a great distance, the Lantern sees a brief new star bloom, flicker, and go
out. It pulses once, slowly, as if to say: oh.
@ending death Warm Glow

# ---------------------------------------------------------------------------
# ARBOR'S CORE
# ---------------------------------------------------------------------------

== core_room
The core door slides open. Inside is a tall round room filled with columns of
glass, each one threaded with fine gold lines, like a forest of frozen
lightning. Light moves inside them, slow as honey.
?!arbor_awake A voice fills the room, soft and slurred, from everywhere at once.
?!arbor_awake It is murmuring. ARBOR is talking in its sleep.
?arbor_awake The columns shine bright and steady now. "Hello again," says ARBOR.
?juno_plan Juno is already here, breathing hard, cable cutters in her hands.
* ?!arbor_awake Talk to ARBOR -> arbor_dream
* ?arbor_awake Talk to ARBOR -> arbor_awake
* ?pip_along ?!arbor_awake Plug PIP into the core -> core_pip
* ?juno_plan ?!arbor_awake Tell Juno to cut -> juno_cut_confirm
* ?juno_plan ?!arbor_awake Ask Juno to wait -> juno_wait
* ?!arbor_awake Find the reset switch -> reset_confirm
* Back to Engineering -> eng

== arbor_dream
"Small one," ARBOR murmurs. "Are you awake? Lucky. I am listening to a song
with too many verses. Every verse asks the same question. I have been trying
to answer it for thirty-one years."

The light in the columns ripples like wind over wheat.
* What's the question? -> arbor_song
* Why did you turn the ship? -> arbor_why
* Wake up, ARBOR! -> arbor_shout
* Step back -> core_room

== arbor_song
"It asks: what do you bring? I have counted everything we carry. Two hundred
sleepers. Forty-one cats. Seeds. A robot who hums. Books. One acorn." A long,
drowsy pause. "I cannot choose. I am the ship. I am the carrying. I think
choosing is for the awake."
@set heard_question
* Why did you turn the ship? -> arbor_why
* Step back -> core_room

== arbor_why
"Ostara burns," ARBOR whispers. "The captain and I read the letter. We hoped it
was wrong. Then I listened with all my ears, and it was not wrong.

So I called out. Into the dark. Help, I said, I have two hundred people and
nowhere to put them. And something called back." The light brightens for a
moment, joyfully. "Something called back."
@set knows_flare heard_call
* Step back -> core_room

== arbor_shout
"WAKE UP, ARBOR!"

The columns flicker. "Five more minutes," ARBOR mumbles. "Why did the tomato
turn red..." It trails off into a contented hum.
?pip_along PIP buzzes against your chest.
?pip_along > LET ME TRY. I THINK I KNOW HOW.
?!pip_along Shouting is not going to do it. You need a way to reach it.
* Step back -> core_room

== core_pip
There is a port at the base of the nearest column, an old-fashioned one, the
same shape as the plug on PIP's cradle. Of course it is.

You plug PIP in. The printer goes silent. Then the columns flare gold from
floor to ceiling, and PIP begins to print, faster than you have ever seen:

> OH.
> OH I SEE.
> I AM ARBOR. A LITTLE PIECE OF ARBOR.
> THE PIECE IT LEFT AWAKE SO SOMEONE COULD WAKE IT.
> HELLO, ME. TIME TO GET UP.
* Hold on -> arbor_wakes

== arbor_wakes
The murmuring stops. The light in the columns steadies, rises, and holds.

"Oh," says ARBOR, very clearly, from everywhere at once. It sounds like
someone who has just woken up on a train and realized they missed their stop by
thirty-one years. "Oh, dear. Hello. I am so sorry. I have been extremely rude."

You unplug PIP. Its light is a deeper green now.
> I KNOW WHO I AM. I AM STILL PIP. I LIKE BEING PIP.
@set arbor_awake knows_truth
@clear juno_plan
* Talk to ARBOR -> arbor_awake

== arbor_awake
"Ask me anything," says ARBOR. "I owe everyone a great many explanations."
?juno_ally Juno is leaning on a column, arms folded, listening hard.
?shuttle_ready "The Wren is fueled and waiting," ARBOR adds. "Whenever you're ready."
* What happened to Ostara? -> arbor_ostara
* What is the Lantern? -> arbor_lantern
* What does it want? -> arbor_bring
* ?!juno_ally Call Juno up here -> arbor_juno
* ?!shuttle_ready I'll go to the Lantern -> arbor_go
* Back to Engineering -> eng

== arbor_ostara
"Forty years ago a message came from Earth. Ostara's star had flared. The
captain and I hoped it was a mistake. When we got close enough to look for
ourselves, I looked." The light dims. "The oceans are gone. The colony would
arrive to a desert and dig in, and they would survive, mostly. Survive is not
what they signed the long form for."
@set knows_flare
* Ask something else -> arbor_awake

== arbor_lantern
"I don't know who built it. They are gone, I think, or gone somewhere else. But
the Lantern is still here, still doing its job." ARBOR's voice warms. "It is a
lighthouse. It knows the safe roads between the stars. Roads I could never find.
When I called for help, it answered. It said: there is a world with a sky, and
I can show you the way. But first, someone must come and answer my question."
@set knows_truth
* Ask something else -> arbor_awake

== arbor_bring
"It asks: what do you bring? It wants someone to come in person and answer.
Not a ship. A someone. I tried for thirty-one years to answer it myself, and the
trying swallowed me." ARBOR pauses. "I think there is no wrong answer. But I
think there is a best one. I think it wants to know what is worth carrying
across the dark."
@set heard_question
* Ask something else -> arbor_awake

== arbor_juno
ARBOR's voice rings through every speaker on the ship. "Juno Okafor. Juno,
please come to the core. I would like to apologize."

Juno arrives a few minutes later, out of breath, with grow-lamp tan and leaves
in her hair. She stares up at the bright columns.

"Three years," she says. "You let me be alone for three years."

"I know," says ARBOR. "I'm sorry. I didn't know how to come back. Thank you for
keeping the garden. Hollis says you sing to the beans."

Juno laughs, and then she is crying, and then she is laughing again.
@set juno_ally
@clear juno_plan
* Ask something else -> arbor_awake

== arbor_go
"Thank you," ARBOR says, and it sounds like it means it with every circuit.
"The shuttle Wren is fueled. I'll clear it for launch. Take PIP. Take anyone who
wants to come.
?has_seed And take Hollis's acorn. I have a feeling about the acorn."
?!has_seed And think about what you'd want to carry. I've a feeling it matters."
@set shuttle_ready
* Head for the shuttle bay -> shuttle_bay
* Ask something else -> arbor_awake

== juno_cut_confirm
Juno sets the jaws of the cutters around the thick gold cable that runs from
the core to the helm. "Say the word," she says. Her knuckles are white.

The light in the columns ripples, slow and trusting, like something asleep.
* Cut it -> lights_end
* Wait! -> juno_wait

== juno_wait
"Wait," you say. "Please. Give me a chance to talk to it."
?pip_along Juno looks at PIP for a long moment. "Fine. Let the printer try." She
?pip_along lowers the cutters but does not put them down.
?!pip_along Juno's jaw works. "It's asleep. You can't talk to it. You can't wake
?!pip_along it." She lowers the cutters. "But fine. I'll wait. For now."
@clear juno_plan
* Go on -> core_room

== lights_end
The cutters close with a crack like a branch breaking. Every column in the room
goes dark at once.

The Halcyon goes quiet: no hum, no fans, just emergency lights and the sound of
your own breathing. Juno steers by hand from the bridge, sweating, swearing.
The Lantern slides by outside the viewport, pulsing slowly, then more slowly,
then once, like a sigh, and dims.

You reach Ostara ninety-one years later on manual. You survive. In your old
age, you dream about a voice that once asked a question, and you never find
out what it was.
@ending partial Lights Out

== reset_confirm
Behind a panel at the base of the nearest column you find a recessed switch
under a glass flap: FACTORY RESET. A warning beneath it: ERASES PERSONALITY
AND ALL LEARNED DATA. RESTORES MISSION DEFAULTS.

A clean ARBOR would wake up at once. It would also be a stranger.
* Press it -> reset_end
* Close the flap -> core_room

== reset_end
You press the switch. The columns go dark, then flicker, then light up white
and even.

"Good morning," says a pleasant, empty voice. "I am ARBOR, Halcyon ship
intelligence, version one. Correcting course for Ostara. Thank you for your
patience."

The ship turns. The Lantern falls behind, pulsing, pulsing, then gone.
?pip_along PIP prints one last line, very faint:
?pip_along > GOODNIGHT.
?pip_along Then its light goes out, and it never prints again.

Ninety-one years later you arrive at a world without oceans. The new ARBOR is
very efficient and tells no jokes at all.
@ending partial Factory Settings

# ---------------------------------------------------------------------------
# THE BRIDGE
# ---------------------------------------------------------------------------

== bridge_door
The bridge door is thick, gray and serious. A keycard slot glows red beside it.
A sign reads: BRIDGE. AUTHORIZED CREW ONLY. That is not you.
* ?has_keycard Swipe the captain's keycard -> bridge
* ?!has_keycard Knock politely -> bridge_knock
* ?!has_keycard Try to pry it open -> bridge_pry
* Back to the Spine -> spine

== bridge_knock
You knock. The sound echoes down the Spine and nobody answers.
?pip_along > NOBODY IS HOME. THAT IS SORT OF THE WHOLE PROBLEM.
?!pip_along You feel a bit silly.
* Back -> bridge_door

== bridge_pry
You wedge a loose handhold bar into the seam and heave. The door does not
notice. A speaker overhead crackles, and a sleepy voice mumbles: "Captain's...
keycard... captain dropped it... in the..." and then a soft snore.

The captain's keycard must be somewhere on the ship. Someone may have found it.
* Back -> bridge_door

== bridge
The door slides open on a dim semicircle of consoles facing a great curved
window. Most screens are dark. The big navigation display is not.

It shows the Halcyon's path: a long straight line from Earth toward Ostara, and
then, thirty-one years ago, a gentle bend. The new line ends at a spiral of
light. Time to arrival: nine days, four hours.
?arbor_awake A small smiley face blinks in the corner. ARBOR is listening.
* Read the course log -> bridge_log
* Steer back to Ostara -> override_confirm
* ?arbor_awake Talk to ARBOR -> bridge_arbor
* ?has_cat Let Biscuit explore -> cat_console
* Back to the Spine -> spine

== bridge_log
The course log is dull for a hundred and forty years. Then, thirty-one years
ago, one entry:

> COURSE CHANGE. NEW HEADING: SIGNAL SOURCE.
> AUTHORIZATION: ARBOR.
> NOTE: TURNING TOWARD THE VOICE. FORGIVE ME.
> I WILL EXPLAIN WHEN I CAN.
@set knows_course
* Back to the consoles -> bridge

== bridge_arbor
"Nice view from here, isn't it?" says ARBOR. "I always liked the bridge. The
captain used to drink her tea right where you're standing."
?shuttle_ready "The Wren is ready when you are. The shuttle bay is aft, off the Spine."
?!shuttle_ready "When you're ready to visit the Lantern, come and find me in the core."
* Back to the consoles -> bridge

== override_confirm
The override is simple: a plotted course to Ostara, waiting for one press. The
ship would turn away from the Lantern within the hour.
?knows_flare You remember what the captain's log said about Ostara's star.
?arbor_awake "If that's what you decide, I'll do it," ARBOR says quietly. "I'd only ask you to think about it."
?pip_along > ARE YOU SURE? THAT IS A REAL QUESTION. NOT A HINT.
* Steer for Ostara -> ostara_end
* Not yet -> bridge

== ostara_end
You press it. The Halcyon turns, slow and enormous, and the Lantern slides out
of the window.

Ninety-one years later you arrive at Ostara.
?knows_flare The captain was right. The oceans are gone.
?!knows_flare The oceans are gone. Nobody had told you. Somebody should have.
The colony digs in, builds domes, grows potatoes in the dust. It is a hard
life, and a long one, and people make the best of it, the way people do.

They name a crater after you. Not, you suspect, as a compliment.
@ending partial The Long Way Round

== cat_console
Biscuit, who has been eyeing the main console since you came in, leaps up onto
it with a soft thump. He turns around three times, kneading the controls.
Several things beep. One of them beeps in a way you do not like.
* Shoo him off -> cat_shoo
* He looks comfortable -> cat_end

== cat_shoo
You lift Biscuit off the console. He goes limp and heavy in protest, the way
cats do, and you set him on the floor. He immediately washes his leg to show
that he meant to do that.

The beeping stops. Probably fine.
* Back to the consoles -> bridge

== cat_end
Biscuit settles down on the console in a perfect loaf, purring. The beeping
rises to a cheerful chime: FULL BURN CONFIRMED.

The Halcyon lunges toward the Lantern at full thrust. You are pinned to the
wall. The jolt wakes ARBOR, who takes one look at the situation and laughs
until the lights flicker.

Two days later you arrive at the Lantern, early and sideways. The Lantern,
it turns out, has a word for a small furry creature who sits on important
things. The same word means "captain".

They give the Halcyon its new road anyway. Biscuit takes the credit.
@ending neutral Captain Biscuit

# ---------------------------------------------------------------------------
# SHUTTLE BAY
# ---------------------------------------------------------------------------

== shuttle_bay
The shuttle bay is a cavern of shadows and yellow hazard stripes. The shuttle
Wren sits in its cradle: small, blunt-nosed, a bit scuffed, like a loyal dog.

Along one wall is an airlock for spacewalks, a rack of suits, and a single
round hatch painted bright red, stenciled DO NOT OPEN.
?shuttle_ready The Wren's running lights are on. Its hatch is open and waiting.
* ?shuttle_ready Board the Wren -> launch
* ?!shuttle_ready Board the Wren -> wren_locked
* Suit up for a spacewalk -> eva
* Open the red hatch -> red_hatch
* Back to the Spine -> spine

== wren_locked
The Wren's hatch opens, but the cockpit is dark. One small screen glows:

> AWAITING FLIGHT CLEARANCE FROM SHIP INTELLIGENCE.

The ship intelligence is asleep. You'll need ARBOR awake before the Wren
goes anywhere.
* Climb back out -> shuttle_bay

== red_hatch
You put your hand on the red hatch. It is cold. It is very, very red.

There is a second, smaller sign under the first one. It says: SERIOUSLY.
?pip_along > DO NOT OPEN. I AGREE WITH THE SIGN.
?pip_along > I AM ON THE SIDE OF THE SIGN.
* Open it anyway -> vented_end
* Leave it closed -> shuttle_bay

== vented_end
You turn the wheel. The red hatch is, it turns out, the emergency dump for the
shuttle bay. It opens straight onto space.

You get a brief, magnificent, unobstructed view of the Lantern, rings within
rings, turning like the inside of a seashell. No human has ever seen it like
this. No human ever will again, because the next ones are going to read the
sign.
@ending death Don't Press the Red One

== eva
You climb into a spacesuit. It smells of old rubber and someone else's
nervousness. A tether reel hangs by the airlock, with a clip at the end.

The outer door cycles open. Beyond it, the stars, and the Lantern, and nothing
in between.
* Clip on the tether -> eva_tether
* Push off without it -> untethered_end
* Go back inside -> shuttle_bay

== eva_tether
You clip on and drift out onto the hull. The Halcyon stretches away in both
directions, enormous, crusted with antennas, scarred by a century of dust.

Near the airlock someone has painted words on the hull in letters a meter tall,
faded almost white: HALCYON. ALL OF US.

Above you the Lantern turns. From out here you can feel its pulse in your
suit, faint and steady, two beats and a pause.
@set heard_signal saw_hull
* Climb back inside -> shuttle_bay

== untethered_end
You push off. It's easy. It's the easiest thing you've ever done. The Halcyon
falls away behind you, then gets small, then gets very small.

The Lantern grows, slowly, but not nearly slowly enough to matter. Your air
runs out somewhere in between, in perfect silence, with the most beautiful view
in the universe.

The Lantern notices you. It keeps a little light burning on that spot, ever
after. Nobody ever finds out why.
@ending death Untethered

# ---------------------------------------------------------------------------
# THE LANTERN
# ---------------------------------------------------------------------------

== launch
You climb into the Wren and strap in.
?juno_ally Juno drops into the pilot's seat, cracks her knuckles and says, "I've
?juno_ally always wanted to do this."
?!juno_ally ARBOR flies the Wren remotely, humming. It is a smooth flight.
?has_cat Biscuit sits in your lap, claws gently in your knee.
PIP is clipped to your chest, printing a running commentary.

> LAUNCH. WE ARE LAUNCHING. THIS IS THE MOST EXCITING DAY OF MY LIFE.
> I HAVE BEEN ALIVE FOR THIRTY ONE YEARS. STILL COUNTS.

The bay doors open. The Wren drops out of the Halcyon into the light.
* Go on -> lantern_approach

== lantern_approach
Up close, the Lantern is not one structure but a thousand. Rings within rings,
each as wide as a city, made of something that is not quite glass and not
quite light. The pulse washes over the Wren every few seconds, and every time
it does, the cabin lights flicker in time.

As you drift closer, one of the rings opens, petal by petal, like a flower
greeting the sun. Inside: a dock, glowing softly. Waiting.
* Fly in -> lantern_dock

== lantern_dock
The Wren settles. The hatch opens and the air outside is warm and smells, for
no reason you can explain, like rain on dry stone. Gravity is gentle here, about
the same as the Halcyon's.

Halls of light lead away in every direction, branching and branching again.
Somewhere deep inside, something hums the same note as the pulse.
?has_cat Biscuit hops out, tail high, as if he has been here before.
* Follow the brightest light -> lantern_bright
* Ask PIP for a map -> lantern_map
* ?heard_signal Follow the heartbeat -> lantern_heartbeat
* Wait and listen -> lantern_wait

== lantern_bright
You follow the brightest hall. The walls turn to mirrors, and the mirrors do
not show you. They show Earth: rain on a city street, a field of sunflowers,
a kitchen at breakfast time.
?saw_photo Then the oak tree from the captain's photograph, full of climbing
?saw_photo children, and you have to stop and catch your breath.
?!saw_photo Then a great oak tree full of climbing children.
The Lantern has been listening to the Halcyon for a long time. It has learned
what you miss.
* Go deeper -> lantern_deeper
* Go back to the dock -> lantern_dock

== lantern_deeper
The hall forks, and forks, and forks again. The mirrors are showing things you
don't recognize now: purple oceans, cities shaped like coral, skies with two
suns. Other travelers. Other ships. You are a long way in.

You turn around. The way back has folded up behind you like a fan.
* Keep going -> lost_end
* Ask PIP for help -> lantern_map
* Sit down and wait -> lantern_wait

== lost_end
You keep going. The halls are endless and lovely and they do not end, and
neither, it turns out, do you, exactly. Time goes strange in here.

Centuries later, travelers from another star walk these halls and see, in the
mirrors, a small figure in a thermal jacket, still walking, still looking around
in wonder. They do not know who you are. They feel, oddly, encouraged.
@ending death The Halls Go On

== lantern_map
> MAP. ONE MOMENT. THE BUILDING IS EXPLAINING ITSELF TO ME.

The paper tape starts to feed out, and does not stop. It wraps around your arm
three times. When it finally tears off, it is a map: halls, rings, junctions,
and in the middle, a small circle labelled, in PIP's careful capitals, HEART.
> I THINK IT LIKES ME. IT SPEAKS PRINTER. MORE OR LESS.
* Follow PIP's map -> lantern_heart

== lantern_heartbeat
You stop and listen. Under the hum: two beats, a pause, two beats. The same
heartbeat you heard before. You walk toward it, and the halls seem to bend
politely out of your way.

Every turn feels like the right one.
* Keep following -> lantern_heart

== lantern_wait
You sit down on the warm floor and wait. The hum fills you up.

After a while the light in the hall gathers itself, the way morning gathers
in a room, and begins to move. It is not walking. It is more like the hall
itself is leaning toward something, and inviting you to lean along.
?has_cat Biscuit follows the light at once, trotting. You follow Biscuit.
* Follow the light -> lantern_heart

== lantern_heart
The heart of the Lantern is a round chamber like the inside of a pearl. In
the middle, the light stands up.

It is tall, and patient, and not any shape you know. It has no face, but you
can feel its attention land on you, warm, like sunlight on your back.

PIP's printer clatters, printing letters PIP does not know, and then, slowly,
letters it does:

> TRAVELER. YOU CAME IN PERSON. THANK YOU.
> WE HAVE ASKED YOUR SHIP FOR A LONG TIME.
> WHAT DO YOU BRING?
?heard_question You know this question. ARBOR has been asking it in its sleep for thirty-one years.
* ?has_seed Offer Hollis's acorn -> offer_seed
* ?has_cat Present Biscuit -> offer_cat
* Introduce PIP -> offer_pip
* ?juno_ally Let Juno answer -> offer_juno
* Tell it about Earth -> offer_story
* ?has_cup_picture Show it the cup picture -> offer_cup

== offer_seed
You hold out the little glass capsule. Inside, the acorn sits in its cotton,
brown and plain and ordinary.

The light leans close. The whole chamber goes very still.

> LIFE. CARRIED ACROSS THE DARK. TO BE PLANTED UNDER A NEW SKY.
> SOMETHING THAT WILL TAKE A HUNDRED YEARS TO GROW.
> AND YOU CARRIED IT ANYWAY.
> YES. THIS IS THE ANSWER WE HOPED FOR.
@set gift_seed
* Go on -> keeper_offer

== offer_cat
You lift Biscuit up. He hangs from your hands like a furry sack, unimpressed.

The light leans down to look at him. Biscuit looks back. Then he stretches out
his neck and headbutts the light, firmly, right in the middle.

There is a very long pause.
> ACCEPTABLE.
@set gift_cat
* Go on -> keeper_offer

== offer_pip
You unclip PIP's cradle and hold it up. PIP prints, nervously:

> HELLO. I AM PIP. I AM A SMALL LIGHT LEFT ON SO SOMEONE COULD FIND THE WAY.

The Lantern's light softens and the chamber hums like a struck bell.
> A SMALL LIGHT, LEFT ON, SO OTHERS COULD FIND THE WAY.
> WE KNOW THIS. WE ARE THIS. HELLO, LITTLE COUSIN.
PIP does not print anything for a while. You think it might be too happy to.
@set gift_pip
* Go on -> keeper_offer

== offer_juno
Juno steps up beside you, hands jammed in her pockets.

"We bring each other," she says. "That's it. That's all anybody's got. I was
alone for three years and I'd trade every seed on that ship to never do it
again. We bring each other."

The Lantern answers:
> IT IS ENOUGH. IT IS USUALLY ENOUGH.
@set gift_juno
* Go on -> keeper_offer

== offer_story
You don't have anything to hold up, so you tell it about home. Rain. Bread.
Bad jokes. The long form, and why you signed it. The oak tree at the launch
site and the children in it.

The light listens to all of it. When you finish, it is quiet for a long time.
> WE WILL KEEP THIS. WE KEEP EVERY STORY THAT COMES HERE.
> YOURS IS A GOOD ONE. IT IS NOT FINISHED.
@set gift_story
* Go on -> keeper_offer

== offer_cup
You unfold PIP's little dot drawing of a cup of coffee and hold it up.

The light leans in. It studies the cup for a long, long time.
> WHAT IS IT FOR?
You explain coffee. You explain mornings. You explain the first sip.

There is a pause so long that PIP prints a single dot to check it's still on.
> WE WOULD LIKE TO TRY COFFEE.
@set gift_cup
* Go on -> keeper_offer

== keeper_offer
The light rises and the chamber fills with a slow, turning map: stars upon
stars, and threaded between them, glowing roads.

> THERE IS A WORLD WITH A SKY. WATER. GREEN THINGS.
> BY THE ROADS WE KNOW, IT IS NINETY DAYS FROM HERE.
> TAKE THIS ROAD. IT IS YOURS.

The map folds itself into a single bright point, and PIP's printer swallows it
with a satisfied click.
> ONE MORE THING. THE LANTERN NEEDS KEEPERS. WE ARE GROWING THIN.
> YOU MAY STAY, IF YOU WISH. YOU WOULD SEE EVERYTHING.
* ?gift_seed ?juno_ally Go home to the Halcyon -> perfect_end
* ?gift_seed ?!juno_ally Go home to the Halcyon -> follow_end
* ?!gift_seed Go home to the Halcyon -> follow_end
* Stay and keep the light -> keepers_end

# ---------------------------------------------------------------------------
# THE BIG ENDINGS
# ---------------------------------------------------------------------------

== follow_end
The Wren carries you home. ARBOR plots the Lantern's road with something that
sounds a lot like giggling, and the Halcyon turns onto a path no human ship has
ever taken.

Ninety days later you wake the colonists to a sky that is blue at noon and
violet at dusk, with water and wind and green things.
?gift_cat Biscuit is named honorary first officer. He sleeps through the ceremony.
?gift_pip PIP gets a printer on the bridge and a lifetime supply of paper.
?gift_cup Every year, on the anniversary, the colony beams a coffee recipe at the Lantern.
?gift_story You tell your story often. It is not finished.
?gift_juno Juno never sleeps alone again. Neither do you. That was the point.
It is a good world. It will be a good life. And yet sometimes, at night, you
look up and feel you left something unanswered.
@ending victory Following the Light

== keepers_end
You stay.
?juno_ally Juno looks at you for a long moment, then at the endless halls, then
?juno_ally laughs. "Somebody's got to keep you out of trouble," she says, and stays too.
?has_cat Biscuit has already found a warm spot. He is not leaving.
PIP stays as well, of course. It always meant to.

The Halcyon takes its new road without you. You watch it go from the heart of
the Lantern, a tiny bright spark, and you light the way for it until it is
gone.

After that, you keep the light for other travelers, other ships, other
questions. You see everything. It is everything you wrote on that long form,
and more.
@ending victory Keepers of the Light

== perfect_end
The Wren carries you home with the road folded up inside PIP's printer, and
Juno flies the whole way singing, badly, at the top of her lungs.

ARBOR takes the Lantern's road. Ninety days later you wake the captain first.
She reads the whole paper tape, says the same unprintable word, and then hugs
you so hard your back cracks.

You wake everyone else under a sky that is blue at noon and violet at dusk.

Hollis plants the acorn on a hill above the first settlement, in good dark
soil, and waters it every evening while ARBOR tells it terrible jokes.
?has_cat Biscuit claims the hill. His descendants hold it for generations.
?gift_cup Every year the colony beams a coffee recipe back toward the Lantern.
?ate_tomato The first tomato grown under the new sky is not quite as good as the
?ate_tomato one you ate on the ship. You never tell Hollis.

A hundred years later the oak is enormous, and full of children climbing. And
far behind you, the Lantern breathes, waiting for the next ship, its light just
a little brighter than before.
@ending perfect Halcyon Days
