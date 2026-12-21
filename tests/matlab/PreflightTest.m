classdef PreflightTest < matlab.unittest.TestCase
% Tests that MATLAB agrees with the pre-flight budget computed in Python.
%
% `tests/fixtures/budget_from_matlab.json` holds values computed by the MATLAB
% functions, and `tests/test_budget.py` checks the Python arithmetic against it.
% This checks that the MATLAB functions still give those values, so a change to
% either side that makes them disagree fails a test.
%
% Run from the repository root with
%
%     matlab -batch "addpath(pwd); addpath('tests/matlab'); runtests('PreflightTest')"

    methods (Test)
        function receiveSpecStillGivesTheFixtureSamples(testCase)
            % Relative to this file: `runtests` on a folder runs from that folder.
            fixture = fullfile(fileparts(mfilename('fullpath')), '..', 'fixtures', 'budget_from_matlab.json');
            cases = jsondecode(fileread(fixture));
            for k = 1:numel(cases.receive)
                c = cases.receive(k);
                ReceiveSpec = effusive.sequences.configureReceiveSpec( ...
                    128, 128, c.frequency_mhz, 0, c.sound_speed_m_s, c.mode, 100, 0, ...
                    c.depth_mm, 3, 100, 84, 1, nan(1, 8), 4);
                testCase.verifyEqual(ReceiveSpec.nSamples, c.n_samples, ...
                    sprintf('%s %.3f MHz %.0f mm %.0f m/s', c.mode, c.frequency_mhz, c.depth_mm, c.sound_speed_m_s));
                testCase.verifyEqual(ReceiveSpec.nSamplesIQ, c.n_samples_iq);
                testCase.verifyEqual(ReceiveSpec.actualEndDepthMm, c.actual_end_depth_mm, 'AbsTol', 1e-9);
            end
        end

        function aBufferFrameUnderTheLimitPasses(testCase)
            testCase.verifyWarningFree(@() effusive.sequences.assertReceiveBufferFits( ...
                testCase.resource(512 * 30 * 300)));
        end

        function aBufferFrameOverTwoGibibytesIsRejected(testCase)
            testCase.verifyError(@() effusive.sequences.assertReceiveBufferFits( ...
                testCase.resource(512 * 30 * 600)), 'effusive:receiveBufferTooLarge');
        end

        function aRingOverFourGibibytesIsRejected(testCase)
            % Four default ensembles stalled the Vantage; two fit.
            testCase.verifyWarningFree(@() effusive.sequences.assertReceiveBufferFits( ...
                testCase.resource(512 * 30 * 300, 2)));
            testCase.verifyError(@() effusive.sequences.assertReceiveBufferFits( ...
                testCase.resource(512 * 30 * 300, 4)), 'effusive:receiveBufferTooLarge');
        end

        function anOddFrameCountIsRejected(testCase)
            % VSX accepts 1 or an even number of frames.
            testCase.verifyError(@() effusive.sequences.assertReceiveBufferFits( ...
                testCase.resource(512 * 30 * 100, 3)), 'effusive:receiveBufferTooLarge');
        end

        function theLimitItselfPasses(testCase)
            rows = 2^31 / (128 * 2);
            testCase.verifyWarningFree(@() effusive.sequences.assertReceiveBufferFits( ...
                testCase.resource(rows)));
        end
    end

    methods (Access = private)
        function Resource = resource(~, rowsPerFrame, numFrames)
            arguments
                ~
                rowsPerFrame
                numFrames = 2
            end
            Resource = struct('RcvBuffer', struct( ...
                'rowsPerFrame', rowsPerFrame, 'colsPerFrame', 128, 'numFrames', numFrames));
        end
    end
end
