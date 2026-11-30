theory Lock_Contract
  imports Main
begin

record lock_state =
  lk_owner :: "nat option"
  lk_depth :: nat

definition lock_acquire :: "nat \<Rightarrow> lock_state \<Rightarrow> lock_state" where
  "lock_acquire who st =
    (if lk_depth st = 0 then st\<lparr>lk_owner := Some who, lk_depth := 1\<rparr>
     else if lk_owner st = Some who then st\<lparr>lk_depth := Suc (lk_depth st)\<rparr>
     else st)"

definition lock_release :: "nat \<Rightarrow> lock_state \<Rightarrow> lock_state" where
  "lock_release who st =
    (if lk_owner st = Some who \<and> lk_depth st > 0 then
       (if lk_depth st = 1 then st\<lparr>lk_owner := None, lk_depth := 0\<rparr>
        else st\<lparr>lk_depth := lk_depth st - 1\<rparr>)
     else st)"

lemma acquire_establishes_owner:
  assumes "lk_depth st = 0"
  shows "lk_owner (lock_acquire who st) = Some who \<and> lk_depth (lock_acquire who st) = 1"
  using assms unfolding lock_acquire_def by simp

lemma final_release_clears_owner:
  assumes "lk_owner st = Some who" and "lk_depth st = 1"
  shows "lk_owner (lock_release who st) = None \<and> lk_depth (lock_release who st) = 0"
  using assms unfolding lock_release_def by simp

end
