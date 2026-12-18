classdef TimeTagIntegrityTest < matlab.unittest.TestCase
% Tests for how effusive counts the RF time-tag verdicts of EchoFrame.
%
% Run from the repository root with
%
%     matlab -batch "addpath(pwd); addpath('tests/matlab'); runtests('TimeTagIntegrityTest')"

    methods (Test)
        function reportThatIsNotCheckedChangesNothing(testCase)
            state = effusive.rf.newTimeTagIntegrity();
            [next, line] = effusive.rf.nextTimeTagIntegrity(state, testCase.report(struct('checked', false)));
            testCase.verifyEqual(next, state);
            testCase.verifyEmpty(line);
        end

        function channelsOffTheTagAreNamed(testCase)
            % Two events of 4 samples on 6 channels; channels 3 and 4 lose the tag.
            RF = zeros(8, 6, 'int16');
            RF(5, :) = int16(7);
            RF(6, :) = int16(2);
            RF(5, 3:4) = int16(-300);
            testCase.verifyEqual(effusive.rf.channelsOffTag(RF, 4, 1), [3, 4]);
            testCase.verifyEmpty(effusive.rf.channelsOffTag(RF, 4, 0));
        end

        function clockDriftIsNotADelay(testCase)
            % 0.09 ms over a 603 ms ensemble, as on the Vantage: about 150 ppm.
            state = effusive.rf.newTimeTagIntegrity();
            [state, line] = effusive.rf.nextTimeTagIntegrity(state, testCase.report(struct( ...
                'delayed', true, 'spanSeconds', 0.603, 'spanErrorSeconds', 9e-5)));
            testCase.verifyEqual(state.nDelayed, 0);
            testCase.verifyEmpty(line);
            [state, ~] = effusive.rf.nextTimeTagIntegrity(state, testCase.report(struct( ...
                'delayed', true, 'spanSeconds', 0.603, 'spanErrorSeconds', 0.014)));
            testCase.verifyEqual(state.nDelayed, 1);
        end

        function healthyEnsemblesAreCountedAndNotLogged(testCase)
            state = effusive.rf.newTimeTagIntegrity();
            for k = 1:3
                [state, line] = effusive.rf.nextTimeTagIntegrity(state, testCase.report());
                testCase.verifyEmpty(line);
            end
            testCase.verifyEqual(state.nChecked, 3);
            testCase.verifyEqual(state.nCorrupted, 0);
            testCase.verifyEqual(state.nDelayed, 0);
        end

        function corruptedEnsembleIsCountedWithItsNumberAndLogged(testCase)
            state = effusive.rf.newTimeTagIntegrity();
            [state, ~] = effusive.rf.nextTimeTagIntegrity(state, testCase.report());
            [state, line] = effusive.rf.nextTimeTagIntegrity(state, testCase.report(struct( ...
                'corrupted', true, 'nChannelDisagreements', 61, 'firstDisagreeingEvent', 19, ...
                'maxChannelSpreadTicks', 1608)));
            testCase.verifyEqual(state.nCorrupted, 1);
            testCase.verifyEqual(state.lastCorrupted, 2);
            testCase.verifySubstring(line, 'Ensemble #2');
            testCase.verifySubstring(line, 'disagree between channels in 61');
            testCase.verifySubstring(line, 'first at event 20');
        end

        function backwardStepAndEarlyStartAreDescribed(testCase)
            state = effusive.rf.newTimeTagIntegrity();
            [~, line] = effusive.rf.nextTimeTagIntegrity(state, testCase.report(struct( ...
                'corrupted', true, 'minStepTicks', -1000, 'minStepEvent', 4)));
            testCase.verifySubstring(line, 'step backwards by 1000 ticks at event 5');
            [~, line] = effusive.rf.nextTimeTagIntegrity(state, testCase.report(struct( ...
                'corrupted', true, 'hasPreviousEnsemble', true, 'gapErrorSeconds', -0.002)));
            testCase.verifySubstring(line, 'starts 2.000 ms before the previous ensemble ended');
        end

        function delayIsCountedWithTheTimeLost(testCase)
            state = effusive.rf.newTimeTagIntegrity();
            [state, line] = effusive.rf.nextTimeTagIntegrity(state, testCase.report(struct( ...
                'delayed', true, 'hasPreviousEnsemble', true, 'gapErrorSeconds', 0.5, ...
                'spanErrorSeconds', 0.25)));
            testCase.verifyEqual(state.nDelayed, 1);
            testCase.verifyEqual(state.lostTimeS, 0.75, 'AbsTol', 1e-12);
            testCase.verifySubstring(line, 'delayed by 750.00 ms');
        end

        function gapWithoutAPreviousEnsembleIsNotCounted(testCase)
            state = effusive.rf.newTimeTagIntegrity();
            [state, ~] = effusive.rf.nextTimeTagIntegrity(state, testCase.report(struct( ...
                'delayed', true, 'hasPreviousEnsemble', false, 'gapErrorSeconds', 9, ...
                'spanErrorSeconds', 0.1)));
            testCase.verifyEqual(state.lostTimeS, 0.1, 'AbsTol', 1e-12);
        end

        function delayAfterAnExpectedPauseIsIgnoredOnce(testCase)
            state = effusive.rf.newTimeTagIntegrity();
            state.ignoreNextDelay = true;
            late = testCase.report(struct('delayed', true, 'hasPreviousEnsemble', true, 'gapErrorSeconds', 3));
            [state, line] = effusive.rf.nextTimeTagIntegrity(state, late);
            testCase.verifyEqual(state.nDelayed, 0);
            testCase.verifyEqual(state.nChecked, 1);
            testCase.verifyEmpty(line);
            testCase.verifyFalse(state.ignoreNextDelay);
            [state, ~] = effusive.rf.nextTimeTagIntegrity(state, late);
            testCase.verifyEqual(state.nDelayed, 1);
        end

        function pauseFlagIsClearedByAHealthyEnsembleToo(testCase)
            state = effusive.rf.newTimeTagIntegrity();
            state.ignoreNextDelay = true;
            [state, ~] = effusive.rf.nextTimeTagIntegrity(state, testCase.report());
            testCase.verifyFalse(state.ignoreNextDelay);
        end

        function corruptionIsNeverIgnored(testCase)
            state = effusive.rf.newTimeTagIntegrity();
            state.ignoreNextDelay = true;
            [state, ~] = effusive.rf.nextTimeTagIntegrity(state, testCase.report(struct( ...
                'corrupted', true, 'nChannelDisagreements', 1)));
            testCase.verifyEqual(state.nCorrupted, 1);
        end

        function longRunsOfEventsAreCountedButLoggedSparingly(testCase)
            state = effusive.rf.newTimeTagIntegrity();
            lines = cell(1, 250);
            late = testCase.report(struct('delayed', true, 'spanErrorSeconds', 0.001));
            for k = 1:250
                [state, lines{k}] = effusive.rf.nextTimeTagIntegrity(state, late);
            end
            testCase.verifyEqual(state.nDelayed, 250);
            logged = find(~cellfun(@isempty, lines));
            testCase.verifyEqual(logged, [1:20 100 200]);
            testCase.verifySubstring(lines{20}, 'Further events are counted');
        end

        function summaryNamesTheCounts(testCase)
            state = effusive.rf.newTimeTagIntegrity();
            state.nChecked = 300;
            state.nCorrupted = 2;
            state.nDelayed = 1;
            state.lostTimeS = 1.234;
            testCase.verifyEqual(effusive.rf.timeTagIntegritySummary(state), ...
                'RF time tags: 300 ensembles checked, 2 corrupted, 1 delayed (1.23 s lost).');
        end

        function metaBytesRoundTripThroughTheLayoutPythonReads(testCase)
            state = effusive.rf.newTimeTagIntegrity();
            state.nCorrupted = 3;
            state.nDelayed = 2;
            state.lostTimeS = 1.5;
            state.lastCorrupted = 118;
            bytes = effusive.napari.metaIntegrityBytes(state);
            testCase.verifyClass(bytes, 'uint8');
            testCase.verifySize(bytes, [1 16]);
            testCase.verifyEqual(typecast(bytes(1:4), 'uint32'), uint32(3));
            testCase.verifyEqual(typecast(bytes(5:8), 'uint32'), uint32(2));
            testCase.verifyEqual(typecast(bytes(9:12), 'single'), single(1.5));
            testCase.verifyEqual(typecast(bytes(13:16), 'uint32'), uint32(118));
        end

        function timeTagsCheckedIsBitTwoOfTheRuntimeFlags(testCase)
            testCase.verifyEqual(effusive.napari.metaRuntimeFlags(false, false), uint32(0));
            testCase.verifyEqual(effusive.napari.metaRuntimeFlags(true, true), uint32(3));
            testCase.verifyEqual(effusive.napari.metaRuntimeFlags(true, false, true), uint32(5));
            testCase.verifyEqual(effusive.napari.metaRuntimeFlags(false, true, true), uint32(6));
        end
    end

    methods (Access = private)
        function report = report(~, overrides)
            % A healthy report with the fields of echoframe_mex('time_tag_report').
            report = struct( ...
                'checked', true, 'corrupted', false, 'delayed', false, ...
                'nEventsChecked', 9000, 'nChannelDisagreements', 0, ...
                'firstDisagreeingEvent', -1, 'maxChannelSpreadTicks', 0, ...
                'maxSpanDifferenceTicks', 0, 'firstTagSeconds', 0, 'lastTagSeconds', 0, ...
                'spanSeconds', 0, 'spanErrorSeconds', 0, 'minStepTicks', 2, ...
                'minStepEvent', 0, 'maxStepTicks', 3, 'maxStepEvent', 0, ...
                'maxStepErrorSeconds', 0, 'hasPreviousEnsemble', false, ...
                'gapSeconds', 0, 'gapErrorSeconds', 0, 'elapsedMs', 0.2);
            if nargin > 1
                names = fieldnames(overrides);
                for k = 1:numel(names)
                    report.(names{k}) = overrides.(names{k});
                end
            end
        end
    end
end
