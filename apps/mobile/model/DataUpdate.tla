----------------------------- MODULE DataUpdate -----------------------------
(* How the phone replaces its data bundle: DatasetStore, EngineHost, Updater. *)
(* Every step that touches the disk is one action, so the process may die     *)
(* between any two of them. Releases are numbered in the order they are built.*)
EXTENDS Naturals, FiniteSets

CONSTANTS Releases,   \* 1..n, published in this order
          MaxKills,   \* times the system kills the process
          MaxDamage,  \* times the files of a bundle go bad on the phone
          Patience    \* deaths while opening one bundle before it is given up
CONSTANTS Guard       \* TRUE: the design as built; FALSE: before this model

None == 0
Kinds == {"good", "refused", "deadly"}   \* opens, is refused, kills the app

VARIABLES
  kind,      \* what each release turns out to be on this phone
  site,      \* newest published release
  dirs,      \* bundles whole on disk
  active, pending, previous, refused, broken,   \* pointer files
  trying, deaths,                       \* bundle being opened, deaths while at it
  engine,    \* step of the engine's thread; "off": no process
  open,      \* bundle the engine has open
  next,      \* bundle being activated or replaced
  installer, incoming,                  \* step of the download, release it brings
  held,      \* a result is on screen or a case is open
  kills,
  proved,    \* only for the proof: every bundle that has opened
  works,     \* pointer file: the bundle that opened last
  damaged, damages   \* bundles whose files went bad, and how often one did
disk == <<dirs, active, pending, previous, refused, broken, trying, deaths>>
vars == <<kind, site, disk, engine, open, next, installer, incoming, held, kills, proved, works, damaged, damages>>

At(p) == IF p \in dirs THEN p ELSE None
Active == At(active)
Pending == IF At(pending) # Active THEN At(pending) ELSE None
Works(r) == kind[r] = "good" /\ r \notin damaged
Free == installer \in {"idle", "download"}      \* the store's lock
\* Built: the engine keeps the lock until the bundle is open, so nothing is replaced while it is being read.
Busy == engine \in {"record", "switch", "forget", "sweep", "back", "back2", "back3"}
                   \cup (IF Guard THEN {"open", "opening"} ELSE {})

Init ==
  /\ kind \in [Releases -> Kinds]
  /\ site = None /\ dirs = {} /\ active = None /\ pending = None /\ previous = None
  /\ refused = None /\ broken = None /\ trying = None /\ deaths = 0
  /\ engine = "off" /\ open = None /\ next = None
  /\ installer = "idle" /\ incoming = None /\ held = FALSE /\ kills = 0
  /\ proved = {} /\ works = None /\ damaged = {} /\ damages = 0

Same(v) == UNCHANGED v

(* ---- the world ---- *)
Publish == /\ site + 1 \in Releases /\ site' = site + 1
           /\ Same(<<kind, disk, engine, open, next, installer, incoming, held, kills, proved, works, damaged, damages>>)

Die == /\ engine' = "off" /\ open' = None /\ next' = None
       /\ installer' = "idle" /\ incoming' = None /\ held' = FALSE
Kill == /\ engine # "off" /\ kills < MaxKills /\ kills' = kills + 1 /\ Die
        /\ Same(<<kind, site, disk, proved, works, damaged, damages>>)
Launch == /\ engine = "off" /\ engine' = "start"
          /\ Same(<<kind, site, disk, open, next, installer, incoming, held, kills, proved, works, damaged, damages>>)
Hold == /\ engine \notin {"off"} /\ held' = ~held
        /\ Same(<<kind, site, disk, engine, open, next, installer, incoming, kills, proved, works, damaged, damages>>)

(* Files go bad while nothing reads them; the next start finds out. *)
Damage == /\ damages < MaxDamage /\ engine = "off" /\ damages' = damages + 1
          /\ \E r \in dirs : damaged' = damaged \cup {r}
          /\ Same(<<kind, site, disk, engine, open, next, installer, incoming, held, kills, proved, works>>)

(* ---- the engine's thread ---- *)
Step(from, to) == engine = from /\ engine' = to
KeepRest == Same(<<kind, site, installer, incoming, held, kills, proved, works, damaged, damages>>)

Begin == /\ engine = "start" /\ Free /\ open' = None
         /\ IF Pending = None THEN engine' = "sweep" /\ Same(next)
            ELSE engine' = "record" /\ next' = Pending
         /\ Same(disk) /\ KeepRest
Record == /\ Step("record", "switch")
          \* Built: only a bundle that has opened is worth falling back to.
          /\ previous' = IF Active # None /\ (Guard => Active = works) THEN Active ELSE previous
          /\ Same(<<dirs, active, pending, refused, broken, trying, deaths, open, next>>) /\ KeepRest
Switch == /\ Step("switch", "forget") /\ active' = next
          /\ Same(<<dirs, pending, previous, refused, broken, trying, deaths, open, next>>) /\ KeepRest
Forget == /\ Step("forget", "sweep") /\ pending' = None
          /\ Same(<<dirs, active, previous, refused, broken, trying, deaths, open, next>>) /\ KeepRest
Sweep == /\ Step("sweep", "open") /\ dirs' = dirs \cap {active, pending, previous}
         /\ Same(<<active, pending, previous, refused, broken, trying, deaths, open, next>>) /\ KeepRest

GivenUp == Guard /\ trying = Active /\ deaths >= Patience
OpenNothing == /\ engine = "open" /\ Free /\ Active = None /\ engine' = "empty"
               /\ Same(<<disk, open, next>>) /\ KeepRest
Try == /\ engine = "open" /\ Free /\ Active # None /\ ~GivenUp /\ engine' = "opening"
       /\ trying' = Active /\ deaths' = IF trying = Active THEN deaths ELSE 0
       /\ Same(<<dirs, active, pending, previous, refused, broken, open, next>>) /\ KeepRest
Opens == /\ engine = "opening" /\ Works(Active) /\ engine' = "ready" /\ open' = Active
         /\ trying' = None /\ deaths' = 0 /\ broken' = None
         /\ Same(<<dirs, active, pending, previous, refused, next>>) /\ works' = Active /\ proved' = proved \cup {Active}
         /\ Same(<<kind, site, installer, incoming, held, kills, damaged, damages>>)
Dies == /\ engine = "opening" /\ kind[Active] = "deadly" /\ Active \notin damaged /\ Die
        /\ deaths' = IF deaths < Patience THEN deaths + 1 ELSE deaths
        /\ Same(<<kind, site, dirs, active, pending, previous, refused, broken, trying, kills, proved, works, damaged, damages>>)
(* A kill while opening looks the same to the next start. *)
KillOpening == /\ engine = "opening" /\ kills < MaxKills /\ kills' = kills + 1 /\ Die
               /\ deaths' = IF deaths < Patience THEN deaths + 1 ELSE deaths
               /\ Same(<<kind, site, dirs, active, pending, previous, refused, broken, trying, proved, works, damaged, damages>>)
Refuse == /\ \/ engine = "opening" /\ (kind[Active] = "refused" \/ Active \in damaged)
             \/ engine = "open" /\ Active # None /\ GivenUp
          /\ Free
          /\ next' = Active
          /\ IF At(previous) = None \/ previous = Active
             THEN /\ engine' = "failed"
                  /\ broken' = IF Guard THEN Active ELSE broken
                  \* Built: the next start tries again, since the deaths may have been the phone's.
                  /\ deaths' = IF Guard THEN 0 ELSE deaths
             ELSE engine' = "back" /\ Same(<<broken, deaths>>)
          /\ Same(<<dirs, active, pending, previous, refused, trying, open>>) /\ KeepRest
(* Built: the refused bundle is noted first, so a kill cannot forget it. *)
Back == /\ Step("back", "back2")
        /\ IF Guard THEN refused' = next /\ Same(active) ELSE active' = previous /\ Same(refused)
        /\ Same(<<dirs, pending, previous, broken, trying, deaths, open, next>>) /\ KeepRest
Back2 == /\ Step("back2", "back3")
         /\ IF Guard THEN active' = previous /\ Same(refused) ELSE refused' = next /\ Same(active)
         /\ Same(<<dirs, pending, previous, broken, trying, deaths, open, next>>) /\ KeepRest
Back3 == /\ Step("back3", "sweep") /\ previous' = None
         /\ Same(<<dirs, active, pending, refused, broken, trying, deaths, open, next>>) /\ KeepRest

(* Leaving the app, or data arriving with nothing open, switches at once.     *)
(* Built: the engine asks again on its own thread whether a result is shown.  *)
SwitchOn == /\ engine \in {"ready", "empty", "failed"} /\ Pending # None
            /\ (engine = "ready" => ~held)
            /\ engine' = IF Guard THEN "start" ELSE "asked"
            /\ open' = IF Guard THEN None ELSE open
            /\ Same(<<disk, next>>) /\ KeepRest
Asked == /\ Step("asked", "start") /\ open' = None /\ Same(<<disk, next>>) /\ KeepRest

(* The message that data cannot be opened has a button to try *)
(* again, off while a download runs, since that may be bringing the repair.   *)
Retry == /\ Guard /\ engine = "failed" /\ installer = "idle" /\ engine' = "start" /\ Same(<<disk, open, next>>) /\ KeepRest

(* ---- the download ---- *)
KeepFiles == Same(<<proved, works, damaged, damages>>)
KeepEngine == Same(<<kind, site, engine, open, next, held, kills>>)
Known == {r \in {Active, Pending} : r # None /\ ~(Guard /\ r = broken)}
Newer == site # None /\ site # refused /\ \A r \in Known : site > r
Check == /\ engine # "off" /\ installer = "idle" /\ Newer
         /\ installer' = "download" /\ incoming' = site /\ Same(disk) /\ KeepEngine /\ KeepFiles
Lock == /\ installer = "download" /\ ~Busy
        /\ installer' = IF Active # incoming \/ (Guard /\ broken = incoming) THEN "clear" ELSE "point"
        /\ Same(<<disk, incoming>>) /\ KeepEngine /\ KeepFiles
Clear == /\ installer = "clear" /\ installer' = "move" /\ dirs' = dirs \ {incoming}
         /\ Same(<<active, pending, previous, refused, broken, trying, deaths, incoming>>) /\ KeepEngine /\ KeepFiles
Move == /\ installer = "move" /\ installer' = "point" /\ dirs' = dirs \cup {incoming}
        /\ Same(<<active, pending, previous, refused, broken, trying, deaths, incoming>>) /\ KeepEngine
        /\ damaged' = damaged \ {incoming} /\ Same(<<proved, works, damages>>)
Point == /\ installer = "point" /\ pending' = incoming
         /\ IF Guard /\ broken = incoming THEN installer' = "repaired" /\ Same(incoming)
            ELSE installer' = "idle" /\ incoming' = None
         /\ Same(<<dirs, active, previous, refused, broken, trying, deaths>>) /\ KeepEngine /\ KeepFiles
(* A repaired bundle is offered like a new one, and fetched once, not for ever. *)
Repaired == /\ installer = "repaired" /\ installer' = "idle" /\ incoming' = None
            /\ refused' = incoming /\ broken' = None /\ trying' = None /\ deaths' = 0
            /\ active' = IF active = incoming THEN None ELSE active
            \* If it worked before, a still newer one must not push it out untried.
            /\ previous' = IF works = incoming THEN incoming ELSE previous
            /\ Same(<<dirs, pending>>) /\ KeepEngine /\ KeepFiles

Engine == Begin \/ Record \/ Switch \/ Forget \/ Sweep \/ OpenNothing \/ Try \/ Opens \/ Dies
          \/ Refuse \/ Back \/ Back2 \/ Back3 \/ Asked
Installer == Check \/ Lock \/ Clear \/ Move \/ Point \/ Repaired
Next == Publish \/ Damage \/ (Kill /\ engine # "opening") \/ KillOpening \/ Launch \/ Hold \/ Engine \/ SwitchOn \/ Retry \/ Installer

Spec == Init /\ [][Next]_vars
        /\ WF_vars(Engine) /\ SF_vars(Check) /\ WF_vars(Installer) /\ WF_vars(Launch) /\ SF_vars(SwitchOn)

(* ---- what must hold ---- *)
Good == {r \in Releases : Works(r)}

\* The files under an open bundle are never removed or replaced.
OpenIsOnDisk == open # None => open \in dirs /\ ~(installer \in {"clear", "move"} /\ incoming = open)

\* A phone that has worked once always has a bundle that works.
KeepsWorking == [][(open # None /\ damages' = damages) => (Good \cap dirs' \cap {active', pending', previous'}) # {}]_vars
\* Once a bundle has opened here, one that has stays on the phone under a pointer.
\* The exception is the moment a given-up bundle is replaced by a checked copy of itself.
NeverStranded == (proved # {} /\ damages = 0 /\ installer # "move") =>
                 (proved \cap dirs \cap {active, pending, previous}) # {}

\* Data never change under a result on the screen.
HeldStays == [][(held /\ held' /\ open # None /\ engine' # "off") => open' = open]_vars

\* Every start ends: with data, with nothing, or with the message that they cannot be opened.
Settled == engine \in {"ready", "empty", "failed"}
Settles == []<>Settled
\* A working bundle on the phone is found again after any deaths.
Recovers == ([](damages = 0) /\ WF_vars(Retry)) => [](proved # {} => []<>(open # None))
\* The newest release, if it works, is in use in the end, unless a result stays on the screen.
Undisturbed == <>[](~held) /\ <>[][~Retry]_vars
\* Enough deaths in a row skip a release, since it may be the killer; its successor is taken.
CatchesUp == Undisturbed => <>[]((site \in Good /\ damages = 0 /\ kills < Patience) => open = site)
\* Data that went bad with nothing to fall back to are fetched again.
Repairs == Undisturbed => []<>((site # None /\ kind[site] = "good" /\ kills < Patience) => open # None)
=============================================================================
