Komodo upstream-prep backup, made 2026-12-21 (read-only copy; no branch, working tree or remote was changed)

linux-komodo.bundle        <- docker volume komodo-work:/work/src/linux-komodo
  requires base ffd33b7ddc716eb3568fff9f8d337a4032d109eb (omamobile upstream, "dt-bindings: display: samsung: document Komodo DECON compatible")
  k0-11-snapshot                         fae26f377f895f586f1cca959f17e3cfb873810f  (kernel #11 = komodo-modem + working tree; stash-style commit)
  komodo-modem                           ace8f10855dff85c156e167c86ec66391be1bbee
  komodo-battery                         685ef6b5b50eafc191cc5cb9ef4ab98c743f19d2
  komodo-f2                              75ccbd795e1dfb70c9a163433260d6fc8aa590f8  (moved from fefa48251 today: + "mfd: sec-acpm: let the S2MPG15 regmap reach LDO22S")
  claude/komodo-tcpc-dt                  fa93622908fabd189183b82929fc7d0e10582a00
  claude/komodo-charger-ilim-stepcc      17e265402f9201455fca58eda1940f37d7f49ba9
  claude/komodo-charger-force-discharge  6cefc8c8c5259838d500794dafe655fa3193c9e2
  restore: git clone/fetch from a tree that has ffd33b7, then: git fetch linux-komodo.bundle 'refs/heads/*:refs/heads/prep/*'
uncommitted-k11.diff       <- git diff in /work/src/linux-komodo (12 files, same content as fae26f377 vs ace8f1085)
status.txt                 <- git status --short in /work/src/linux-komodo

omamobile-komodo.bundle    <- ~/Desktop/pixel-linux/omamobile, komodo ^origin/main
  komodo       4dc152ed1a81f3d38fa6c1ae22ddd617be1dd849
  requires origin/main e698a36418b209f28ed97301628d192c43e965fa (derekross/omamobile)
uncommitted-device-komodo-0.0.8-screen-off.diff <- ~/Desktop/pixel-linux/power-patches/omamobile/

loose-patches/
  01-komodo-idle-guard.patch       <- ~/Desktop/pixel-linux/handoff-2026-12-14/cpuidle/
  02-komodo-idle-states.patch      <- ~/Desktop/pixel-linux/handoff-2026-12-14/cpuidle/
  gs-decon-idle.patch              <- ~/Desktop/pixel-linux/handoff-2026-12-14/ksleep/usage/
  queue-diag.patch                 <- ~/Desktop/pixel-linux/handoff-2026-12-14/ksleep/acpm/  (diagnostics)
  usb-02-tcpm-fixed.patch          <- ~/Desktop/pixel-linux/handoff-2026-12-14/delivery-1216/usb/02-tcpm-fixed.patch
  usb-03-komodo-pd-fixed.patch     <- ~/Desktop/pixel-linux/handoff-2026-12-14/delivery-1216/usb/03-komodo-pd-fixed.patch
  f2-patches-fix/0001-mfd-sec-acpm-let-the-S2MPG15-regmap-reach-LDO22S.patch <- komodo-work:/work/build/f2-patches/fix/

--- Pushed copy (branch claude/project-thread-e9z32x-backup), 2026-12-21 ---
omamobile-komodo.bundle in this copy was rebuilt with Mark's local identities
(a personal email and a LAN host identity) rewritten to
Марк Сикорский <75419115+marksikorsky@users.noreply.github.com>, author and committer.
Trees are identical; only these commit hashes changed. komodo is now 6f3e676e4730324bd5a914b9e12a8d3bfef30ccc
(was 4dc152ed1a81f3d38fa6c1ae22ddd617be1dd849). The original bundle stays on the Mac in ~/komodo-work/upstream-prep.
old -> new:
ff490e4ff55fdea473fd61acb9607f81073607d6 -> 49312a9df5d1b4308baabed258d0264c56b17de3  omamobile-device-komodo 0.0.7: slow memory while the panel is off, ASP
c369c8e279e0956587f454ded2ce2317132453a9 -> 11b1bb73596394111d24c2591803f2a3836d09eb  omamobile-device-komodo 0.0.9: haptics and feedbackd rules, no black f
ac266da0b906aa5e32f57e931679499a7b23c46c -> 958525d0f9e06adda045991ba668e186c8d512aa  omamobile-modem-sit 0.3.64: IMS readiness and a fallback IP type for t
0b3140cd3662b9ffc20071e995d874d37c3ffda3 -> 719448dfaa2e04d4d95769641a495cb416d9dd5f  omamobile-mmd 0.1.6: voice and SMS follow IMS readiness, not the inter
cd125c5d6865c510959141f7dc50bb6c53631be8 -> cf103d689bedbd632732cd99d291f057906d1e1c  omaphone, omatel, omamessages: IMS readiness patches
b6f0e57c4ee88486803520f958df5cbc2b9f99d7 -> 740b30db421321a8987b4a3b6c47fb16eecdeed2  omamobile-shell 0.2.179: key handling update with tests
2cb7950a12e7ebad13150b5070344419c1014392 -> a159193e9451fabe1d8c4f563cd1953e623a5f86  omamobile-gnss: a DNS miss at boot no longer aborts the chroot hosts f
763520853860e5022befdcc7235eaab2f232c483 -> 1a69be05c142c61edf5e83cd66b7ad41b7b0e8b6  tools/extract-camera-data: Pixel 9 Pro XL IMX858 ultrawide, front and 
4dc152ed1a81f3d38fa6c1ae22ddd617be1dd849 -> 6f3e676e4730324bd5a914b9e12a8d3bfef30ccc  omamobile-device-komodo: load the haptics driver at boot
