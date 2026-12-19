classdef ConnectedProbeTest < matlab.unittest.TestCase
% Tests that a probe is refused unless it is the selected one.

    methods (Test)
        function matchingProbesPass(testCase)
            testCase.verifyEmpty(effusive.vantage.connectedProbeMismatch( ...
                'L22-14v', hex2dec('02AB18'), true, hex2dec('02AB18')));
            testCase.verifyEmpty(effusive.vantage.connectedProbeMismatch( ...
                'MiniProbe', -1, true, -1));
        end

        function aProbeWithoutIdIsNotTheL22(testCase)
            % The MiniProbe connected while the L22-14v is selected.
            message = effusive.vantage.connectedProbeMismatch( ...
                'L22-14v', hex2dec('02AB18'), true, -1);
            testCase.verifySubstring(message, 'has no ID');
        end

        function aProbeWithIdIsNotTheMiniProbe(testCase)
            message = effusive.vantage.connectedProbeMismatch( ...
                'MiniProbe', -1, true, hex2dec('02AB18'));
            testCase.verifySubstring(message, '02AB18');
        end

        function anotherIdIsRefused(testCase)
            message = effusive.vantage.connectedProbeMismatch( ...
                'L35-16vX', hex2dec('02AB28'), true, hex2dec('02AB18'));
            testCase.verifySubstring(message, '02AB28');
        end

        function noProbeIsRefused(testCase)
            message = effusive.vantage.connectedProbeMismatch( ...
                'L22-14v', hex2dec('02AB18'), false, -1);
            testCase.verifySubstring(message, 'No probe');
        end
    end
end
