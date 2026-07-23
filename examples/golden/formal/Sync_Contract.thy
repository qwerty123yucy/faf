theory Sync_Contract
  imports Main
begin

definition strictly_synchronized :: "'cpu set \<Rightarrow> 'cpu set \<Rightarrow> bool" where
  "strictly_synchronized targets acknowledged \<longleftrightarrow> targets \<subseteq> acknowledged"

lemma strictly_synchronizedI:
  assumes "\<And>cpu. cpu \<in> targets \<Longrightarrow> cpu \<in> acknowledged"
  shows "strictly_synchronized targets acknowledged"
  using assms by (auto simp: strictly_synchronized_def)

end
