theory Tx_Contract
  imports Lock_Contract
begin

definition run_tx :: "nat \<Rightarrow> lock_state \<Rightarrow> int \<times> lock_state" where
  "run_tx who st =
    (let (acq_rc, mid) = lock_acquire who st in
     if acq_rc \<noteq> 0 then (acq_rc, mid)
     else lock_release who mid)"

definition tx_preserves_clean_release_spec :: bool where
  "tx_preserves_clean_release_spec \<longleftrightarrow>
    (\<forall>who st. who > 0 \<and> lk_owner st = None \<and> lk_depth st = 0 \<longrightarrow>
      run_tx who st = (0, st))"

end
