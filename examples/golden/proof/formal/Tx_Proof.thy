theory Tx_Proof
  imports Tx_Contract
begin

(* Notice: Tx_Proof uses ONLY Lock_Contract's exported lemmas,
   never unfolding lock_acquire_def or lock_release_def! *)
theorem tx_preserves_clean_release:
  "tx_preserves_clean_release_spec"
proof (unfold tx_preserves_clean_release_spec_def run_tx_def, intro allI impI)
  fix who :: nat and st :: lock_state
  assume free: "lk_depth st = 0"
  have acq: "lk_owner (lock_acquire who st) = Some who \<and> lk_depth (lock_acquire who st) = 1"
    using acquire_establishes_owner[OF free] .
  then show "lk_owner (lock_release who (lock_acquire who st)) = None \<and>
             lk_depth (lock_release who (lock_acquire who st)) = 0"
    using final_release_clears_owner by blast
qed

end
