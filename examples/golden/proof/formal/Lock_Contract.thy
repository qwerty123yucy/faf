theory Lock_Contract
  imports Main
begin

definition u32_max :: nat where
  "u32_max = 4294967295"

record lock_state =
  lk_owner :: "nat option"
  lk_depth :: nat

definition lock_well_formed :: "lock_state \<Rightarrow> bool" where
  "lock_well_formed st \<longleftrightarrow>
    (lk_depth st = 0 \<longleftrightarrow> lk_owner st = None) \<and> lk_depth st \<le> u32_max"

definition lock_acquire :: "nat \<Rightarrow> lock_state \<Rightarrow> int \<times> lock_state" where
  "lock_acquire who st =
    (if who = 0 then (-1, st)
     else if lk_depth st = 0 then (0, st\<lparr>lk_owner := Some who, lk_depth := 1\<rparr>)
     else if lk_owner st \<noteq> Some who then (-1, st)
     else if lk_depth st = u32_max then (-2, st)
     else (0, st\<lparr>lk_depth := Suc (lk_depth st)\<rparr>))"

definition lock_release :: "nat \<Rightarrow> lock_state \<Rightarrow> int \<times> lock_state" where
  "lock_release who st =
    (if who > 0 \<and> lk_owner st = Some who \<and> lk_depth st > 0 then
       (if lk_depth st = 1 then (0, st\<lparr>lk_owner := None, lk_depth := 0\<rparr>)
        else (0, st\<lparr>lk_depth := lk_depth st - 1\<rparr>))
     else (-1, st))"

lemma acquire_establishes_owner:
  assumes "who > 0" and "lk_depth st = 0"
  shows "lock_acquire who st = (0, st\<lparr>lk_owner := Some who, lk_depth := 1\<rparr>)"
  using assms unfolding lock_acquire_def by simp

lemma final_release_clears_owner:
  assumes "who > 0" and "lk_owner st = Some who" and "lk_depth st = 1"
  shows "lock_release who st = (0, st\<lparr>lk_owner := None, lk_depth := 0\<rparr>)"
  using assms unfolding lock_release_def by simp

end
