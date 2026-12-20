# ADR 0003: Scheduling evidence is simulation, labelled as such
Status: accepted (2026-12-20).
Context: no public dataset captures return-from-interruption sessions.
Decision: measure scheduling in a simulator whose ground truth differs
from the planner (learning rate, decay exponent, observation noise), print
ablations, and label every number as simulation. The mastery model, by
contrast, is measured on real ASSISTments interactions.
Rejected: claiming learning gains from simulation; tuning on the evaluation
seeds (weights were tuned on a separate seed, then frozen).
