theory Tx_Proof
  imports Tx_Contract
begin

theorem tx_preserves_clean_release:
  "tx_preserves_clean_release_spec"
proof (unfold tx_preserves_clean_release_spec_def, intro allI impI)
  fix who :: nat and st :: lock_state
  assume h: "who > 0 \<and> lk_owner st = None \<and> lk_depth st = 0"
  then have pos: "who > 0" and d0: "lk_depth st = 0" and o0: "lk_owner st = None"
    by simp_all
  have acq: "lock_acquire who st = (0, st\<lparr>lk_owner := Some who, lk_depth := 1\<rparr>)"
    using acquire_establishes_owner[OF pos d0] .
  let ?mid = "st\<lparr>lk_owner := Some who, lk_depth := 1\<rparr>"
  have rel: "lock_release who ?mid = (0, ?mid\<lparr>lk_owner := None, lk_depth := 0\<rparr>)"
    by (rule final_release_clears_owner) (use pos in simp_all)
  have eq_st: "?mid\<lparr>lk_owner := None, lk_depth := 0\<rparr> = st"
    using o0 d0 by simp
  show "run_tx who st = (0, st)"
    using acq rel eq_st unfolding run_tx_def by simp
qed

end
