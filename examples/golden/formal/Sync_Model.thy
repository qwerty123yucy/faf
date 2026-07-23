theory Sync_Model
  imports Sync_Contract
begin

record 'cpu sync_state =
  targets :: "'cpu set"
  acknowledged :: "'cpu set"
  returned :: bool

definition valid_return :: "'cpu sync_state \<Rightarrow> bool" where
  "valid_return state \<longleftrightarrow>
    (returned state \<longrightarrow> targets state \<subseteq> acknowledged state)"

theorem strict_sync_return:
  assumes "valid_return state" and "returned state"
  shows "strictly_synchronized (targets state) (acknowledged state)"
  using assms by (auto simp: valid_return_def strictly_synchronized_def)

end
