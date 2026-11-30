theory Tx_Contract
  imports Lock_Contract
begin

definition run_tx :: "nat \<Rightarrow> lock_state \<Rightarrow> lock_state" where
  "run_tx who st = lock_release who (lock_acquire who st)"

definition tx_preserves_clean_release_spec :: bool where
  "tx_preserves_clean_release_spec \<longleftrightarrow>
    (\<forall>who st. lk_depth st = 0 \<longrightarrow>
      lk_owner (run_tx who st) = None \<and> lk_depth (run_tx who st) = 0)"

end
